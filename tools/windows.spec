# Build with python -m PyInstaller --clean --noconfirm tools/windows.spec
from pathlib import Path

root = Path(SPECPATH).parent
scripts = root / "scripts"
icon = root / "assets/context-window.ico"

a = Analysis(
    [str(scripts / "window_tool.pyw")],
    pathex=[str(scripts)],
    datas=[(str(icon), "assets"), (str(scripts / "rates.json"), "."),
           (str(root / "LICENSE"), "."), (str(root / "licenses"), "licenses"),
           (str(root / "THIRD_PARTY_NOTICES.md"), ".")],
    excludes=["PyQt5", "PyQt6", "PySide6.QtNetwork", "certifi", "tkinter", "unittest", "test"],
)

def include(entry):
    path = entry[0].replace("\\", "/").lower()
    name = path.rsplit("/", 1)[-1]
    if name.startswith(("msvcp140", "vcruntime140", "concrt140", "vccorlib140",
                        "vcamp140", "vcomp140", "api-ms-win-", "ucrtbase")):
        return False
    if path.startswith("pyside6/"):
        if "/plugins/" in path:
            return path.endswith(("/platforms/qwindows.dll", "/imageformats/qico.dll"))
        if path.endswith(".dll"):
            return name in {"qt6core.dll", "qt6gui.dll", "qt6widgets.dll", "pyside6.abi3.dll"}
        if "/qml/" in path or "/translations/" in path:
            return False
    return True

a.binaries = [item for item in a.binaries if include(item)]
a.datas = [item for item in a.datas if include(item)]
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [],
          name="CodexContextWindow-windows-x64", icon=str(icon), console=False, upx=False)
