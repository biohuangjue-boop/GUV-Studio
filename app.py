"""Stable Windows entry point for source launches and the frozen executable."""

if __name__ == "__main__":
    import multiprocessing

    multiprocessing.freeze_support()
    from guvstudio.cli import main

    raise SystemExit(main())
else:
    from guvstudio.batch import batch as batch
    from guvstudio.cli import main as main
    from guvstudio.desktop.window import App as App
    from guvstudio.project.share import archive as archive
