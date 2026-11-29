"""Tandem.exe / the AppImage: double-click opens the app (starting the background service if needed);
with arguments it is the `tandem` command line (`Tandem.AppImage doctor`, `Tandem.exe up`)."""
import os
import sys


def _quiet_streams() -> None:
    # A windowed Windows build has no console: print() would fail. Send output to the log in the data folder.
    if sys.stdout is None or sys.stderr is None:
        from tandem.config import home
        home().mkdir(parents=True, exist_ok=True)
        log = open(home() / "tandem.log", "a", buffering=1, encoding="utf-8")  # noqa: SIM115
        sys.stdout = sys.stdout or log
        sys.stderr = sys.stderr or log


if __name__ == "__main__":
    _quiet_streams()
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    from tandem.cli import main
    sys.exit(main(sys.argv[1:] or ["app"]))
