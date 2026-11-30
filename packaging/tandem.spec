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

# The app window (Qt WebEngine) needs these Qt libraries and nothing else: the PySide6 hooks also collect every
# QML module, 3D, charts, multimedia... (about 150 MB). Found with ldd on the engine, its helper process and the
# platform plugins; a missing one shows up in the smoke tests (`tandem window --selftest`) on both systems.
import re  # noqa: E402

QT_KEEP = {"Core", "DBus", "EglFSDeviceIntegration", "Gui", "Network", "OpenGL", "Positioning", "PrintSupport", "Qml",
           "QmlMeta", "QmlModels", "QmlWorkerScript", "Quick", "QuickWidgets", "Svg", "WaylandClient", "WebChannel",
           "WebEngineCore", "WebEngineWidgets", "Widgets", "WlShellIntegration", "XcbQpa"}
QT_LIB = re.compile(r"(?:lib)?Qt6([A-Za-z0-9]+)\.(?:so|dll|dylib)")
PY_MOD = re.compile(r"PySide6/Qt([A-Za-z0-9]+)\.(?:abi3\.so|pyd)$")


def _wanted(dest: str) -> bool:
    d = dest.replace("\\", "/")
    if "/Qt/qml/" in d or "/qml/" in d and d.startswith("PySide6/"):
        return False  # QML modules: the window is widgets, not QML
    if "/translations/" in d and "PySide6" in d:
        return d.endswith("qtwebengine_locales/en-US.pak")  # the engine needs one locale; Tandem's text is its own
    if d.endswith("qtwebengine_devtools_resources.pak") or "/plugins/qmltooling/" in d:
        return False
    name = d.rsplit("/", 1)[-1]
    if "platformthemes/libqgtk3" in d or name.startswith(("libgtk-3.so", "libgdk-3.so")):
        return False  # Qt's GTK theme plugin would ship its own GTK, which can clash with the system's
    m = QT_LIB.search(d.rsplit("/", 1)[-1])
    if m and "PySide6" in d and m.group(1) not in QT_KEEP:
        return False
    m = PY_MOD.search(d)
    if m and m.group(1) not in QT_KEEP:
        return False
    return True


def _trim(toc):
    return [t for t in toc if _wanted(t[0])]


targets = [_trim(t) if isinstance(t, list) else t for t in targets]
coll = COLLECT(*targets, name="Tandem", strip=False, upx=False)  # noqa: F821
