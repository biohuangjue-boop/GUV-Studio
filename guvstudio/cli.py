"""Command-line dispatch. Avoid creating a GUI in spawned workers."""

import argparse


def create_root():
    import sys

    if sys.platform == "darwin":
        from tkinterdnd2 import Tk
    else:
        from tkinter import Tk
    return Tk()


def main():
    parser = argparse.ArgumentParser(description="GUV Studio")
    parser.add_argument("--batch", help=argparse.SUPPRESS)
    parser.add_argument("paths", nargs="*")
    args = parser.parse_args()
    if args.batch:
        from guvstudio.batch import batch

        return batch(args.batch)
    from guvstudio.desktop.window import App

    root = create_root()
    App(root, args.paths)
    root.mainloop()
    return 0
