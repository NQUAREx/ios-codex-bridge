"""A local, token-protected MJPEG preview of Instruments screenshots."""
import asyncio
import io
import secrets
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, suppress

from PIL import Image

from pymobiledevice3.lockdown_service_provider import LockdownServiceProvider
from pymobiledevice3.service_connection import ServiceConnection
from pymobiledevice3.services.dvt.instruments.dvt_provider import DvtProvider
from pymobiledevice3.services.dvt.instruments.screenshot import Screenshot


def jpeg_frame(data: bytes) -> bytes:
    with Image.open(io.BytesIO(data)) as source:
        source.thumbnail((1050, 1200))
        output = io.BytesIO()
        source.convert("RGB").save(output, "JPEG", quality=72)
    return output.getvalue()


class ScreenPreview:
    def __init__(
        self,
        developer: Callable[[], AbstractAsyncContextManager[LockdownServiceProvider]],
        wda_stream: Callable[[], AbstractAsyncContextManager[ServiceConnection]],
    ) -> None:
        self.developer = developer
        self.wda_stream = wda_stream
        self.source = "instruments"
        self.server: asyncio.Server | None = None
        self.path = ""
        self.viewers: set[asyncio.Task] = set()

    async def start(self, source: str) -> str:
        if self.source != source:
            await self.stop()
        if self.server is None:
            self.source = source
            self.path = "/" + secrets.token_urlsafe(24)
            self.server = await asyncio.start_server(self.handle_viewer, "127.0.0.1", 0, limit=8192)
        port = self.server.sockets[0].getsockname()[1]
        return f"http://127.0.0.1:{port}{self.path}"

    async def stop(self) -> None:
        server = self.server
        self.server = None
        if server is not None:
            server.close()
        viewers = tuple(self.viewers)
        for viewer in viewers:
            viewer.cancel()
        await asyncio.gather(*viewers, return_exceptions=True)
        if server is not None:
            await server.wait_closed()

    async def relay_wda(self, writer: asyncio.StreamWriter) -> None:
        async with self.wda_stream() as stream:
            await stream.sendall(b"GET / HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
            header = bytearray()
            async with asyncio.timeout(15):
                while b"\r\n\r\n" not in header and len(header) < 8192:
                    part = await stream.recv_any()
                    if not part:
                        return
                    header.extend(part)
            response, sep, body = header.partition(b"\r\n\r\n")
            if not sep:
                return
            # WDA already prefixes each multipart boundary delimiter with "--".
            writer.write(response.replace(b"boundary=--BoundaryString", b"boundary=BoundaryString") + sep + body)
            await writer.drain()
            while not writer.is_closing():
                async with asyncio.timeout(20):
                    data = await stream.recv_any(65536)
                    if not data:
                        return
                    writer.write(data)
                    await writer.drain()

    async def handle_viewer(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        self.viewers.add(task)
        try:
            async with asyncio.timeout(5):
                request = await reader.readuntil(b"\r\n\r\n")
            first_line = request.split(b"\r\n", 1)[0].split()
            if len(first_line) != 3 or first_line[:2] != [b"GET", self.path.encode()]:
                writer.write(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                await writer.drain()
                return
            if self.source == "wda":
                await self.relay_wda(writer)
                return
            async with self.developer() as rsd, DvtProvider(rsd) as provider, Screenshot(provider) as screenshot:
                writer.write(
                    b"HTTP/1.1 200 OK\r\nContent-Type: multipart/x-mixed-replace; boundary=frame\r\n"
                    b"Cache-Control: no-store\r\nConnection: close\r\n\r\n"
                )
                while not writer.is_closing():
                    async with asyncio.timeout(20):
                        data = await screenshot.get_screenshot()
                        jpeg = await asyncio.to_thread(jpeg_frame, data)
                        writer.write(
                            f"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: {len(jpeg)}\r\n\r\n".encode()
                            + jpeg + b"\r\n"
                        )
                        await writer.drain()
                    await asyncio.sleep(0.25)
        except (OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, TimeoutError):
            return
        finally:
            self.viewers.discard(task)
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()
