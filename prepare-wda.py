"""Package the official iPhone Appium runner as an IPA for iLoader."""
import argparse
import os
import plistlib
from copy import copy
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

APP = "WebDriverAgentRunner-Runner.app/"
RUNNER_INFO = APP + "Info.plist"
TEST_INFO = APP + "PlugIns/WebDriverAgentRunner.xctest/Info.plist"

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("source", type=Path)
parser.add_argument("output", type=Path)
parser.add_argument("--iloader", action="store_true", help="Use a nested bundle ID that iLoader accepts.")
args = parser.parse_args()
os.umask(0o077)
with ZipFile(args.source) as source:
    runner = plistlib.loads(source.read(RUNNER_INFO))
    test = plistlib.loads(source.read(TEST_INFO))
    if args.iloader:
        test["CFBundleIdentifier"] = runner["CFBundleIdentifier"] + ".WebDriverAgentRunner"
    test_info = plistlib.dumps(test, fmt=plistlib.FMT_BINARY)
    with ZipFile(args.output, "x") as ipa:
        for original in source.infolist():
            path = PurePosixPath(original.filename)
            if not original.filename.startswith(APP) or ".." in path.parts:
                continue
            if any(part.endswith(".dSYM") for part in path.parts):
                continue
            member = copy(original)
            member.filename = "Payload/" + original.filename
            data = test_info if args.iloader and original.filename == TEST_INFO else source.read(original)
            ipa.writestr(member, data)
with ZipFile(args.output) as ipa:
    if ipa.testzip() is not None:
        raise RuntimeError("The resulting IPA failed CRC validation")
