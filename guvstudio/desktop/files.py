"""Open a local file or directory in the system's associated application."""

import os
import subprocess
import sys
from pathlib import Path


def open_local(path):
    if sys.platform == "darwin":
        subprocess.Popen(["/usr/bin/open", str(Path(path).resolve())])
    else:
        os.startfile(path)
