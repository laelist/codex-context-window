"""Exercise the packaged Windows app, including its HTTPS dependencies."""
import argparse
from pathlib import Path
import ssl
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PyInstaller.archive.readers import CArchiveReader

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import updates


def verify_tls_data(executable):
    # Recreate the frozen ssl module's view of its data using the build Python.
    # Some Windows runtimes load a local CA rejection list during SSLContext().
    bundle = CArchiveReader(str(executable))
    with TemporaryDirectory() as folder:
        base = Path(folder)
        name = "codex-rejected-cas.pem"
        if name in bundle.toc:
            (base / name).write_bytes(bundle.extract(name))
        with patch.object(ssl, "__file__", str(base / "ssl.py")):
            try:
                context = ssl.create_default_context()
            except FileNotFoundError as error:
                raise AssertionError("Packaged updater lacks a required TLS data file") from error
        if not context.check_hostname or context.verify_mode != ssl.CERT_REQUIRED:
            raise AssertionError("HTTPS certificate and host verification must be enabled")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--github", action="store_true", help="Also query public release metadata")
    options = parser.parse_args()
    exe = ROOT / "dist" / updates.ASSET
    verify_tls_data(exe)
    print("Packaged TLS data OK")
    subprocess.run([str(exe), "--check-build", updates.VERSION], timeout=45, check=True)
    wrong = subprocess.run([str(exe), "--check-build", "invalid"], timeout=45)
    if wrong.returncode != 1:
        raise AssertionError("Unexpected exit code for mismatched version")
    print("Offline preflight and version rejection OK")
    if options.github:
        subprocess.run([str(exe), "--check-build", updates.VERSION, "--github"],
                       timeout=60, check=True)
        print("Packaged GitHub update check OK")


if __name__ == "__main__":
    main()
