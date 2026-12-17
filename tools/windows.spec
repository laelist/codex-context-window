# Build with python -m PyInstaller --clean --noconfirm tools/windows.spec
from pathlib import Path
from hashlib import sha256
import ssl

root = Path(SPECPATH).parent
scripts = root / "scripts"
icon = root / "assets/context-window.ico"

# Some CPython distributions load a CA rejection list next to ssl.py.
# Only include the reviewed public certificate, never a user or system CA store.
tls_data = []
rejections = Path(ssl.__file__).with_name("codex-rejected-cas.pem")
if rejections.name in Path(ssl.__file__).read_text(encoding="utf-8"):
    fingerprint = "c916ce1b14ed8ca69e9b5c9fab22799a900dd610d6d4ec9b1347f4fd48e53718"
    if not rejections.is_file() or sha256(rejections.read_bytes()).hexdigest() != fingerprint:
        raise RuntimeError("Missing or unreviewed Python CA rejection list")
    tls_data.append((str(rejections), "."))

a = Analysis(
    [str(scripts / "window_tool.pyw")],
    pathex=[str(scripts)],
    datas=tls_data + [(str(icon), "assets"), (str(scripts / "rates.json"), "."),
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
