"""tandem.com on Windows: the console `tandem` command next to the windowed Tandem.exe (Windows file names
ignore case, so it is a .com: `tandem doctor` in a terminal finds it before Tandem.exe)."""
import sys

if __name__ == "__main__":
    from tandem.cli import main
    sys.exit(main(sys.argv[1:]))
