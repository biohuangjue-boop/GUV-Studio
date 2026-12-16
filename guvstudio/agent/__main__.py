from multiprocessing import freeze_support

if __name__ == "__main__":
    freeze_support()
    from guvstudio.agent.cli import main

    raise SystemExit(main())
