"""User-initiated stable releases from one public repository. No Codex or Git credentials."""
import hashlib
import json
import os
from pathlib import Path
import re
import ssl
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from urllib.parse import urlsplit
from urllib.request import HTTPSHandler, HTTPRedirectHandler, Request, build_opener

VERSION = "1.0.3"
REPOSITORY = "laelist/codex-context-window"
RELEASES = f"https://github.com/{REPOSITORY}/releases"
API = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
ASSET = "CodexContextWindow-windows-x64.exe"
MAX_SIZE = 150 * 1024 * 1024
STARTUP_GRACE_SECONDS = 5
HOSTS = frozenset(("github.com", "release-assets.githubusercontent.com",
                   "objects.githubusercontent.com", "github-releases.githubusercontent.com"))


class UpdateError(Exception):
    """An invalid or untrusted update. Never install it."""


@dataclass(frozen=True)
class Release:
    version: str
    size: int
    sha256: str

    @property
    def url(self):
        return f"{RELEASES}/download/v{self.version}/{ASSET}"


def version_tuple(text):
    if not isinstance(text, str) or not re.fullmatch(r"(?:0|[1-9][0-9]{0,7})(?:\.(?:0|[1-9][0-9]{0,7})){2}", text):
        raise UpdateError("Invalid version")
    return tuple(map(int, text.split(".")))


def parse_release(data):
    if not isinstance(data, dict) or data.get("draft") is not False or data.get("prerelease") is not False:
        raise UpdateError("Expected a stable public release")
    tag = data.get("tag_name")
    if not isinstance(tag, str) or not tag.startswith("v"):
        raise UpdateError("Invalid release tag")
    if version_tuple(tag[1:]) <= version_tuple(VERSION):
        return None
    assets = data.get("assets")
    if not isinstance(assets, list):
        raise UpdateError("Missing assets")
    candidates = [a for a in assets if isinstance(a, dict) and a.get("name") == ASSET]
    if len(candidates) != 1:
        raise UpdateError("Missing or ambiguous Windows asset")
    item = candidates[0]
    size, digest = item.get("size"), item.get("digest")
    if type(size) is not int or not 0 < size <= MAX_SIZE:
        raise UpdateError("Invalid size")
    if not isinstance(digest, str) or not re.fullmatch("sha256:[0-9a-f]{64}", digest):
        raise UpdateError("Missing GitHub SHA-256")
    release = Release(tag[1:], size, digest[7:])
    if item.get("browser_download_url") != release.url or item.get("state") != "uploaded":
        raise UpdateError("Unexpected download target")
    return release


def _validate_url(url, metadata=False):
    parts = urlsplit(url)
    if metadata:
        allowed = url == API
    else:
        allowed = parts.scheme == "https" and parts.netloc in HOSTS and not parts.fragment
    if not allowed:
        raise UpdateError("Unexpected redirect")


class _GitHubOnly(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _validate_url(newurl, req.full_url == API)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _client():
    return build_opener(HTTPSHandler(context=ssl.create_default_context()), _GitHubOnly())


def _open(url):
    _validate_url(url, url == API)
    request = Request(url, headers={"User-Agent": f"Context-Window/{VERSION}",
                                    "Accept": "application/vnd.github+json" if url == API else "application/octet-stream"})
    return _client().open(request, timeout=15)


def check():
    with _open(API) as response:
        body = response.read(1024 * 1024 + 1)
        if len(body) > 1024 * 1024:
            raise UpdateError("Metadata too large")
    return parse_release(json.loads(body))


def preflight(args):
    """Offline during installation. Only --github explicitly requests a live check."""
    if args not in ([VERSION], [VERSION, "--github"]):
        return 1
    try:
        if len(args) == 2:
            check()
        else:
            _client()
    except Exception:
        return 2
    return 0


def download(release, directory):
    """Create a new local file only. Never overwrite an existing download."""
    start = time.monotonic()
    path = None
    try:
        with _open(release.url) as response:
            with tempfile.NamedTemporaryFile(mode="wb", dir=directory, prefix=".cw-",
                                             suffix=".exe", delete=False) as out:
                path = Path(out.name)
                digest = hashlib.sha256()
                count = 0
                read = getattr(response, "read1", response.read)
                while True:
                    block = read(256 * 1024)
                    count += len(block)
                    if count > release.size or time.monotonic() - start > 180:
                        raise UpdateError("Download limit exceeded")
                    if not block:
                        break
                    digest.update(block)
                    out.write(block)
                out.flush()
                os.fsync(out.fileno())
        if count != release.size or digest.hexdigest() != release.sha256:
            raise UpdateError("Asset verification failed")
        return path
    except BaseException:
        if path:
            path.unlink(missing_ok=True)
        raise


def _verified(path, release):
    if path.is_symlink() or path.stat().st_size != release.size:
        return False
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest() == release.sha256


def _retry_locked(operation):
    # Windows may release a process handle before unlocking the executable.
    for delay in (0.05, 0.1, 0.2, 0.4, 0.8):
        try:
            return operation()
        except OSError as error:
            if not isinstance(error, PermissionError) and getattr(error, "winerror", None) not in (
                    32, 33, 1224):
                raise
            time.sleep(delay)
    return operation()


def _unchanged(expected, actual):
    return (os.path.samestat(expected, actual) and expected.st_size == actual.st_size
            and expected.st_mtime_ns == actual.st_mtime_ns)


def _restore(current, backup, previous, installed):
    # A competing file must survive even if it appeared during a retry.
    if not _unchanged(previous, backup.lstat()):
        raise UpdateError("The backup changed during installation")
    try:
        target = current.lstat()
    except FileNotFoundError:
        backup.rename(current)
        return
    if installed is None or not _unchanged(installed, target):
        raise UpdateError("The executable changed during installation")
    os.replace(backup, current)


def _swap(current, staged, launch):
    # Renames on the same volume. Refuse to overwrite a user's backup file.
    backup = current.with_suffix(f".v{VERSION}.bak")
    if backup.exists() or backup.is_symlink() or current.is_symlink():
        raise UpdateError("Backup path occupied or target is a link")
    previous, candidate = current.lstat(), staged.lstat()
    installed = None
    current.rename(backup)
    try:
        _retry_locked(lambda: staged.rename(current))
        installed = candidate
        process = launch(current)
        # The old window stays open while this worker observes the new GUI.
        # Even a clean exit during startup leaves the user without a window.
        try:
            code = process.wait(timeout=STARTUP_GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            code = process.poll()
        if code is not None:
            raise UpdateError(f"New app closed during startup (exit code {code})")
    except BaseException:
        _retry_locked(lambda: _restore(current, backup, previous, installed))
        raise
    return backup


def install(release, staged):
    """Called after a user confirms. Only a packaged Windows build can replace itself."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        raise UpdateError("Use the source release")
    current = Path(sys.executable)
    if (staged.parent != current.parent or not staged.name.startswith(".cw-")
            or staged.suffix != ".exe" or staged == current or not _verified(staged, release)):
        raise UpdateError("Staged executable changed")
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    args = dict(env=env, cwd=current.parent, creationflags=subprocess.CREATE_NO_WINDOW)
    # Before touching the installed file, validate Qt startup and the embedded version.
    subprocess.run([str(staged), "--check-build", release.version], timeout=45,
                   check=True, stdin=subprocess.DEVNULL, **args)
    if not _verified(staged, release):
        raise UpdateError("Staged executable changed")
    return _swap(current, staged, lambda path: subprocess.Popen([str(path)], **args))
