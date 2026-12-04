"""Install the Android USB tools in a private Termux directory from the local APT index."""
import hashlib
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import urlopen

PREFIX = Path("/data/data/com.termux/files/usr")
TERMUX_HOME = PREFIX.parent / "home"
INSTALL = TERMUX_HOME / ".local/share/ios-codex-bridge"
ARCHIVES = INSTALL / "archives"
MIRROR = "https://packages.termux.dev/apt/termux-main/"
PACKAGES = [
    "termux-api", "usbmuxd", "libimobiledevice", "libimobiledevice-glue",
    "libplist", "libusb", "libusbmuxd", "libtatsu", "libc++",
]


def fetch(record: str) -> Path:
    values = dict(line.split(": ", 1) for line in record.splitlines() if ": " in line and not line.startswith(" "))
    archive = ARCHIVES / Path(values["Filename"]).name
    data = archive.read_bytes() if archive.exists() else b""
    if hashlib.sha256(data).hexdigest() != values["SHA256"]:
        with urlopen(MIRROR + values["Filename"], timeout=30) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != values["SHA256"]:
            raise RuntimeError(f"Checksum mismatch for {archive.name}")
        archive.write_bytes(data)
    return archive


def main() -> None:
    os.umask(0o077)
    ARCHIVES.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.pop("LD_PRELOAD", None)
    env.update(PREFIX=str(PREFIX), HOME=str(TERMUX_HOME), PATH=f"{PREFIX}/bin:/system/bin", TMPDIR=str(PREFIX / "tmp"))
    index = subprocess.check_output(
        [PREFIX / "bin/apt-cache", "--no-all-versions", "show", *PACKAGES], text=True, env=env
    )
    with ThreadPoolExecutor(max_workers=5) as workers:
        archives = list(workers.map(fetch, index.strip().split("\n\n")))
    for archive in archives:
        subprocess.run(["dpkg-deb", "-x", archive, INSTALL], check=True)
    proot_prefix = INSTALL / PREFIX.relative_to("/")
    for name in ("termux-api", "termux-callback"):
        link = PREFIX / "libexec" / name
        if not link.exists() and not link.is_symlink():
            link.symlink_to(proot_prefix / "libexec" / name)
    print(f"Installed in {INSTALL}")


if __name__ == "__main__":
    main()
