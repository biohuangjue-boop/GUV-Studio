"""Command-line dispatch. Avoid creating a GUI in spawned workers."""

import argparse


def main():
    parser = argparse.ArgumentParser(description="GUV Studio")
    parser.add_argument("--batch", help=argparse.SUPPRESS)
    parser.add_argument("paths", nargs="*")
    args = parser.parse_args()
    if args.batch:
        from guvstudio.batch import batch

        return batch(args.batch)
    import tkinter as tk

    from guvstudio.desktop.window import App

    root = tk.Tk()
    App(root, args.paths)
    root.mainloop()
    return 0
