"""Local iPhone bridge over MCP stdio."""
import asyncio
import io
import os
from contextlib import aclosing, asynccontextmanager
from typing import Annotated, Literal

from mcp.server.mcpserver import Image, MCPServer
from PIL import Image as PillowImage
from pydantic import Field
from pymobiledevice3 import usbmux
from pymobiledevice3.exceptions import ConnectionFailedError, MuxException, WdaError
from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.remote.rsd_tunnel import PreferredRsdTunnel
from pymobiledevice3.service_connection import ServiceConnection
from pymobiledevice3.services.accessibilityaudit import AccessibilityAudit
from pymobiledevice3.services.dvt.instruments.dvt_provider import DvtProvider
from pymobiledevice3.services.dvt.instruments.process_control import ProcessControl
from pymobiledevice3.services.dvt.instruments.screenshot import Screenshot
from pymobiledevice3.services.installation_proxy import InstallationProxyService
from pymobiledevice3.services.wda import WdaServiceClient

from preview import ScreenPreview


@asynccontextmanager
async def lifespan(_server):
    try:
        yield
    finally:
        await preview.stop()


mcp = MCPServer("ios_bridge", lifespan=lifespan)
device_lock = asyncio.Lock()
wda_session: tuple[str, str] | None = None
Point = Annotated[int, Field(ge=0)]
BundleID = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9.-]{0,254}$")]


async def select_usb():
    devices = [device for device in await usbmux.list_devices() if device.connection_type == "USB"]
    serial = os.environ.get("IOS_BRIDGE_UDID")
    if serial:
        devices = [device for device in devices if device.matches_udid(serial)]
    if len(devices) != 1:
        raise RuntimeError("Connect one paired iPhone over USB, or set IOS_BRIDGE_UDID.")
    return devices[0]


@asynccontextmanager
async def lockdown():
    device = await select_usb()
    async with await create_using_usbmux(serial=device.serial, autopair=False) as client:
        if not client.paired:
            raise RuntimeError("Unlock the iPhone and complete pairing with bridge pmd lockdown pair.")
        yield client


@asynccontextmanager
async def developer():
    device = await select_usb()
    async with PreferredRsdTunnel(serial=device.serial, autopair=False) as rsd:
        yield rsd


@asynccontextmanager
async def wda_stream():
    device = await select_usb()
    async with await ServiceConnection.create_using_usbmux(device.serial, 9100) as stream:
        yield stream


preview = ScreenPreview(developer, wda_stream)

@asynccontextmanager
async def wda():
    global wda_session
    async with lockdown() as client:
        try:
            yield WdaServiceClient(client, port=8100, timeout=15)
        except ConnectionFailedError as error:
            wda_session = None
            raise RuntimeError("WDA port 8100 is unavailable. Start the trusted XCTest runner with bridge wda-start.") from error
        except WdaError as error:
            if "invalid session" in str(error).casefold():
                wda_session = None
                raise RuntimeError("The WDA session ended. Call the tool again to open a new session.") from error
            raise


async def session(client: WdaServiceClient) -> str:
    global wda_session
    serial = client.service_provider.udid
    if wda_session is None or wda_session[0] != serial:
        wda_session = (serial, await client.start_session())
    return wda_session[1]


@mcp.tool()
async def status() -> dict:
    """Check the paired iPhone, iOS version and Developer Mode over USB."""
    async with device_lock, asyncio.timeout(12):
        try:
            async with lockdown() as client:
                return {
                    "connected": True,
                    "transport": "USB",
                    "model_identifier": client.all_values.get("ProductType"),
                    "ios": str(client.product_version),
                    "developer_mode": await client.get_developer_mode_status(),
                }
        except (MuxException, OSError, RuntimeError) as error:
            return {"connected": False, "detail": str(error)}


@mcp.tool()
async def list_apps(query: str = "") -> list[dict]:
    """List installed iPhone apps, optionally filtered by name or bundle ID."""
    async with device_lock, asyncio.timeout(20), lockdown() as client:
        async with InstallationProxyService(client) as service:
            apps = await service.browse(attributes=["CFBundleIdentifier", "CFBundleDisplayName", "CFBundleName"])
    result = []
    for app in apps:
        bundle_id = app.get("CFBundleIdentifier", "")
        name = app.get("CFBundleDisplayName") or app.get("CFBundleName") or bundle_id
        if query.casefold() in f"{name} {bundle_id}".casefold():
            result.append({"name": name, "bundle_id": bundle_id})
    return sorted(result, key=lambda app: app["name"].casefold())


@mcp.tool()
async def screenshot() -> Image:
    """Capture the physical iPhone screen as PNG via Instruments. Requires Developer Mode."""
    async with device_lock, asyncio.timeout(30), developer() as rsd:
        async with DvtProvider(rsd) as provider, Screenshot(provider) as service:
            data = await service.get_screenshot()
    with PillowImage.open(io.BytesIO(data)) as image:
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
    return Image(data=buffer.getvalue(), format="png")


@mcp.tool()
async def launch_app(bundle_id: BundleID) -> dict:
    """Launch an installed iPhone app by bundle ID via Instruments."""
    async with device_lock, asyncio.timeout(30), developer() as rsd:
        async with DvtProvider(rsd) as provider, ProcessControl(provider) as service:
            pid = await service.launch(bundle_id, kill_existing=False)
    return {"bundle_id": bundle_id, "pid": pid}


@mcp.tool()
async def accessibility_items(limit: Annotated[int, Field(ge=1, le=100)] = 30) -> list[dict]:
    """Traverse focusable accessibility items in the frontmost app via Apple AX Audit."""
    items = []
    async with device_lock, asyncio.timeout(50), developer() as rsd:
        async with AccessibilityAudit(rsd) as audit, aclosing(audit.iter_elements()) as elements:
            async for element in elements:
                items.append({"label": element.caption, "description": element.spoken_description})
                if len(items) >= limit:
                    break
    return items


@mcp.tool()
async def wda_status() -> dict:
    """Check the installed and running WebDriverAgent on the iPhone's USB port 8100."""
    async with device_lock, asyncio.timeout(20), wda() as client:
        return await client.get_status()


@mcp.tool()
async def ui_tree() -> str:
    """Get the frontmost app's XML hierarchy, including labels and element bounds. Requires WDA."""
    async with device_lock, asyncio.timeout(25), wda() as client:
        return await client.get_source(await session(client))


@mcp.tool()
async def window_size() -> dict:
    """Get the current screen size in WDA points for tap and swipe coordinates."""
    async with device_lock, asyncio.timeout(20), wda() as client:
        return await client.get_window_size(await session(client))


@mcp.tool()
async def tap(x: Point, y: Point) -> None:
    """Tap x, y in WDA screen points. Requires WDA."""
    async with device_lock, asyncio.timeout(25), wda() as client:
        active = await session(client)
        await client._request_json("POST", f"/session/{active}/wda/tap", {"x": x, "y": y})


@mcp.tool()
async def swipe(
    x1: Point, y1: Point, x2: Point, y2: Point,
    duration: Annotated[float, Field(ge=0.05, le=5)] = 0.3,
) -> None:
    """Touch and drag between two screen points. Requires WDA."""
    async with device_lock, asyncio.timeout(25), wda() as client:
        await client.swipe(x1, y1, x2, y2, duration, session_id=await session(client))


@mcp.tool()
async def scroll(direction: Literal["down", "up"]) -> None:
    """Scroll vertically around the middle of the current app. Requires WDA."""
    async with device_lock, asyncio.timeout(25), wda() as client:
        active = await session(client)
        size = await client.get_window_size(active)
        x = size["width"] // 2
        top, bottom = int(size["height"] * 0.28), int(size["height"] * 0.75)
        start, end = (bottom, top) if direction == "down" else (top, bottom)
        await client.swipe(x, start, x, end, duration=0.15, session_id=active)


@mcp.tool()
async def tap_element(
    selector: Annotated[str, Field(min_length=1, max_length=2000)],
    using: Literal["accessibility id", "predicate string", "class chain", "xpath"] = "accessibility id",
) -> None:
    """Find and tap an element by accessibility identifier or XCTest selector. Requires WDA."""
    methods = {"predicate string": "-ios predicate string", "class chain": "-ios class chain"}
    async with device_lock, asyncio.timeout(25), wda() as client:
        active = await session(client)
        element = await client.find_element(methods.get(using, using), selector, active)
        await client.click(element, active)


@mcp.tool()
async def type_text(text: Annotated[str, Field(min_length=1, max_length=4000)]) -> None:
    """Type text in the currently focused field. Requires WDA."""
    async with device_lock, asyncio.timeout(30), wda() as client:
        await client.send_keys(text, await session(client))


@mcp.tool()
async def reset_wda_session() -> dict:
    """Forget the local WDA session after restarting the XCTest runner."""
    global wda_session
    async with device_lock:
        wda_session = None
    return {"reset": True}


@mcp.tool()
async def start_preview(source: Literal["auto", "instruments", "wda"] = "auto") -> dict:
    """Open a local live screen URL. Use the WDA stream when its port is available."""
    async with device_lock, asyncio.timeout(15), lockdown() as client:
        if not await client.get_developer_mode_status():
            raise RuntimeError("Enable Developer Mode on the iPhone.")
        if source != "instruments":
            try:
                async with asyncio.timeout(4), wda_stream():
                    pass
            except (ConnectionFailedError, TimeoutError):
                if source == "wda":
                    raise RuntimeError("Start WebDriverAgent to use the WDA stream.") from None
                source = "instruments"
            else:
                source = "wda"
        return {"url": await preview.start(source), "format": "MJPEG", "source": source}


@mcp.tool()
async def stop_preview() -> dict:
    """Stop the local iPhone screen preview and close its viewers."""
    async with device_lock:
        await preview.stop()
    return {"stopped": True}


if __name__ == "__main__":
    os.umask(0o077)
    mcp.run(transport="stdio")
