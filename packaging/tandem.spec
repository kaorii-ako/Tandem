# PyInstaller spec (one-folder). Build from the repository root:
#   pyinstaller --noconfirm --distpath build/dist --workpath build/work packaging/tandem.spec
# Produces build/dist/Tandem/ with the app binary; on Windows also tandem.com (console) and tandem.ico.
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent  # noqa: F821 (PyInstaller defines SPECPATH)
SRC = ROOT / "src" / "tandem"
WIN = sys.platform == "win32"

# Everything Tandem ships besides Python code, at the same relative paths (found through tandem.resources).
datas = [(str(SRC / "web" / "static"), "tandem/web/static"),
         (str(SRC / "schema.sql"), "tandem"),
         (str(SRC / "system" / "catalog.yaml"), "tandem/system"),
         (str(SRC / "agent" / "pi.Containerfile"), "tandem/agent")]
binaries, hidden = [], []
# sqlite-vec is a compiled SQLite extension (vec0.so / vec0.dll): it must travel with its package
for pkg in ("sqlite_vec",):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hidden += h
datas += copy_metadata("tandem")  # importlib.metadata.version("tandem") works in the frozen app
# uvicorn picks its loop/protocol modules by name at runtime; Tandem imports some modules inside functions
for pkg in ("uvicorn", "tandem"):
    hidden += collect_submodules(pkg, on_error="ignore")
hidden += collect_submodules("mcp", filter=lambda n: not n.startswith("mcp.cli"), on_error="ignore")
for pkg in ("jsonschema_specifications",):
    d, b, h = collect_all(pkg)
    datas += d
    hidden += h
datas += copy_metadata("mcp") + copy_metadata("anthropic") + copy_metadata("openai")

common = dict(pathex=[str(ROOT / "src")], binaries=binaries, datas=datas, hiddenimports=hidden,
              excludes=["tkinter", "pytest", "IPython", "matplotlib"], noarchive=False)

app = Analysis([str(ROOT / "packaging" / "entry_app.py")], **common)  # noqa: F821
app_pyz = PYZ(app.pure)  # noqa: F821
app_exe = EXE(app_pyz, app.scripts, [], exclude_binaries=True,  # noqa: F821
              name="Tandem" if WIN else "tandem", console=not WIN,
              icon=str(ROOT / "packaging" / "windows" / "tandem.ico") if WIN else None)
targets = [app_exe, app.binaries, app.datas]

if WIN:  # the console command, sharing the same folder of libraries
    cli = Analysis([str(ROOT / "packaging" / "entry_cli.py")], **common)  # noqa: F821
    cli_exe = EXE(PYZ(cli.pure), cli.scripts, [], exclude_binaries=True, name="tandem-cli", console=True,  # noqa: F821
                  icon=str(ROOT / "packaging" / "windows" / "tandem.ico"))
    targets += [cli_exe, cli.binaries, cli.datas]

coll = COLLECT(*targets, name="Tandem", strip=False, upx=False)  # noqa: F821
