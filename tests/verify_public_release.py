"""Opt-in live check for the public download; never signs in, uploads, or starts the retrieved file."""

import argparse
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from guvstudio import __version__, updates
from package_setup import digest, verify_installer
from tools.publish import HASH_FILE


def verify(directory, direct=False):
    stop = threading.Event()
    release = updates.check_latest(stop, direct=direct)
    setup = directory / updates.SETUP
    if release.version != __version__ or release.newer() or release.sha256 != digest(setup):
        raise ValueError("Public latest version or SHA does not match this build.")
    if release != updates.parse_manifest((directory / updates.MANIFEST).read_bytes()):
        raise ValueError("Release manifest differs from the local publication.")
    print(
        f"Anonymous update check passed for {release.version}. No upgrade offered to the same version.",
        flush=True,
    )
    with updates._open(f"{updates.LATEST}/download/{HASH_FILE}", direct=direct) as response:
        if response.read(512) != (directory / HASH_FILE).read_bytes():
            raise ValueError("Public hash file mismatch.")
    print("Public SHA-256 file verified.", flush=True)
    # Validate the pinned, version-specific update URL as well as the stable link shared with new users.
    with updates._open(release.url, direct=direct) as response:
        if response.read(2) != b"MZ" or int(response.headers.get("Content-Length", 0)) != release.size:
            raise ValueError("Unexpected versioned installer response.")
    with tempfile.TemporaryDirectory(prefix="guv-public-") as td:
        dest = Path(td) / "public-download.bin"
        last = -1

        def progress(done, total):
            nonlocal last
            step = int(done * 10 / total)
            if last != step:
                print(f"Anonymous public download {step * 10}%", flush=True)
                last = step

        with dest.open("xb") as handle:
            stable = SimpleNamespace(url=f"{updates.LATEST}/download/{updates.SETUP}", size=release.size)
            updates._stream(stable, handle, stop, progress, direct=direct)
        updates.verify_file(dest, release)
        verify_installer(dest)
        print("Anonymous stable setup and versioned update links both work. Full SHA-256", release.sha256)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", type=Path)
    parser.add_argument(
        "--direct",
        action="store_true",
        help="Use the same opt-in, one-shot direct HTTPS request as the desktop updater",
    )
    args = parser.parse_args()
    verify(args.release.resolve(), args.direct)
