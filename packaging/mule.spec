# PyInstaller spec for MULE.exe (a one-folder build: dist/MULE/MULE.exe).
#
#     powershell -ExecutionPolicy Bypass -File tools\build_c_engine.ps1
#     pyinstaller --noconfirm packaging\mule.spec
#
# Bundles the game, its assets and config, every mod (with its network weights),
# the C engine DLL, pygame, numpy, Pillow and cffi. No console window.
# packaging/mule.iss then turns dist/MULE into "Install MULE.exe".
import os

from PyInstaller.utils.hooks import collect_submodules

ROOT = os.path.dirname(SPECPATH)                 # the repo (this file is in packaging/)
SKIP_DIRS = {"__pycache__", ".pytest_cache"}
SKIP_EXT = {".pyc", ".pyo", ".o", ".c", ".log", ".jsonl", ".tmp"}


def tree(top):
    """(file, folder in the bundle) for every data file under ROOT/top."""
    out = []
    for dirpath, dirnames, filenames in os.walk(os.path.join(ROOT, top)):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        rel = os.path.relpath(dirpath, ROOT)
        for name in filenames:
            if os.path.splitext(name)[1].lower() in SKIP_EXT or name.endswith(".old.dll"):
                continue
            out.append((os.path.join(dirpath, name), rel))
    return out


dll = os.path.join(ROOT, "mule_game", "sim", "c_engine", "mule_engine.dll")
if not os.path.exists(dll):
    raise SystemExit("build the C engine first: tools\\build_c_engine.ps1")

# Mods are imported by name at run time (modding.py), so PyInstaller cannot see
# them: their modules are listed by hand, and the folders are copied whole too
# (mod.toml, sprites, weights) so modding.discover() finds them.
datas = tree("mule_game") + tree("mods") + [(os.path.join(SPECPATH, "mule.ico"), "packaging")]
hidden = collect_submodules("mule_game") + collect_submodules("mods") + ["main", "_cffi_backend"]

a = Analysis(
    [os.path.join(SPECPATH, "mule_launcher.py")],
    pathex=[ROOT],
    datas=datas,
    hiddenimports=hidden,
    excludes=["tkinter", "matplotlib", "scipy", "pandas", "torch", "IPython", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="MULE",
    icon=os.path.join(SPECPATH, "mule.ico"),
    console=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="MULE", upx=False)
