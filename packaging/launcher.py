"""PyInstaller entry point: no arguments -> one-click web UI; with arguments -> CLI."""
import multiprocessing

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from ut2psp.__main__ import run
    run()
