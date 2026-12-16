from multiprocessing import freeze_support

if __name__ == "__main__":
    freeze_support()
    from guvstudio.cli import main

    raise SystemExit(main())
