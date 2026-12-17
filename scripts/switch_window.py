"""Switch the user-level Codex context window using the local app-server."""
import argparse
import json
from i18n import tr
import os
from pathlib import Path
from queue import Empty, Queue
import shutil
import subprocess
import sys
from threading import Thread
from time import monotonic

# The app-server removes the TOML key when the requested value is JSON null.
PRESETS = {"default": None, "500K": 500000, "800K": 800000}


def codex_binary():
    if os.name != "nt":
        binary = shutil.which("codex")
        if binary:
            return binary
        user = Path.home()
        folders = [user / ".local/bin", user / ".codex/bin", user / ".npm-global/bin",
                   user / ".volta/bin", Path("/usr/local/bin"), Path("/snap/bin")]
        nvm = Path(os.environ.get("NVM_DIR") or user / ".nvm") / "versions/node"
        folders.extend(sorted(nvm.glob("*/bin"), key=lambda p: p.stat().st_mtime, reverse=True))
        for folder in folders:
            candidate = folder / "codex"
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
        raise RuntimeError(tr("找不到 Codex CLI。请先在此 Ubuntu 用户下安装 Codex 并确认 codex --version 可用。"))
    directory = Path(os.environ["LOCALAPPDATA"]) / "OpenAI" / "Codex" / "bin"
    installed = list(directory.glob("*/codex.exe"))
    if installed:
        return str(max(installed, key=lambda path: path.stat().st_mtime))
    # Avoid the implicit Windows current-directory lookup for a portable EXE.
    for entry in os.get_exec_path():
        folder = Path(entry.strip('"'))
        if folder.is_absolute():
            candidate = folder / "codex.exe"
            if candidate.is_file():
                return str(candidate)
    raise RuntimeError(tr("找不到 Codex 桌面端或 codex.exe。"))


def codex_home():
    override = os.environ.get("CODEX_HOME")
    if override:
        return Path(override).expanduser().resolve()

    # Explorer can predate a change to the user's environment.
    profile = Path.home()
    if os.name == "nt":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as key:
                value, kind = winreg.QueryValueEx(key, "CODEX_HOME")
                if kind in (winreg.REG_EXPAND_SZ, winreg.REG_SZ) and value.strip():
                    return Path(os.path.expandvars(value)).expanduser().resolve()
        except OSError:
            pass
    return (profile / ".codex").resolve()


class AccountConflict(RuntimeError):
    """The active workspace and quota owner differ. Never reuse cached usage."""


def account_scope(account_id, user_id):
    """Match Codex account and user fields without persisting either identifier."""
    import hashlib
    if not all(isinstance(x,str) and x.strip() for x in (account_id,user_id)):
        return None
    key=json.dumps([account_id,user_id],separators=(",",":")).encode()
    return hashlib.sha256(key).hexdigest()


def configure(preset=None, *, details=False, limits=False, with_plan=False):
    home = codex_home()
    binary = codex_binary()
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    env = dict(os.environ, CODEX_HOME=str(home))
    if os.name != "nt":
        # npm launchers using /usr/bin/env node may live outside the desktop PATH.
        env["PATH"] = str(Path(binary).parent) + os.pathsep + env.get("PATH", os.defpath)
    key = "model_context_window"
    process = subprocess.Popen(
        [binary, "app-server", "--listen", "stdio://"],
        cwd=home, env=env,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    messages = Queue()

    def read_messages():
        for line in process.stdout:
            try:
                messages.put(json.loads(line))
            except ValueError:
                continue
        messages.put(None)

    def send(packet):
        process.stdin.write(json.dumps(packet).encode("utf-8") + b"\n")
        process.stdin.flush()

    poll_deadline=monotonic()+12 if limits else None

    def call(number, method, params):
        send({"id": number, "method": method, "params": params})
        deadline = monotonic() + (30 if method == "initialize" and os.name != "nt" else 12)
        if limits:deadline=min(deadline,poll_deadline)
        while monotonic() < deadline:
            try:
                message = messages.get(timeout=max(0.01, deadline - monotonic()))
            except Empty:
                break
            if message is None:
                raise RuntimeError(tr("Codex 配置服务已退出。"))
            if message.get("id") == number:
                if "error" in message:
                    raise RuntimeError(message["error"].get("message", tr("Codex 配置请求失败。")))
                return message["result"]
        raise RuntimeError(tr("读取 Codex 配置超时，请稍后重试。"))

    reader = Thread(target=read_messages, daemon=True)
    reader.start()
    try:
        call(1, "initialize", {"clientInfo": {"name": "context_window_switch", "version": "1.0"}})
        send({"method": "initialized"})
        if limits:
            reply=call(5,"account/read",{"refreshToken":False})
            account=reply.get("account") or {}
            plan=account.get("planType")
            if account.get("type") not in ("chatgpt","chatgptAuthTokens"):
                return plan,{"_signed_out":True}
            workspace=(reply.get("workspaceRouting") or {}).get("chatgptAccountId")
            try:
                result=call(6,"account/rateLimits/read",{"excludeResetCreditDetails":True})
            except (OSError,RuntimeError):
                result={}
            account_id=result.get("accountId") or workspace
            if workspace and workspace!=account_id:
                raise AccountConflict(tr("额度和登录账号不一致。"))
            result["_scope"]=account_scope(account_id,reply.get("userId"))
            return plan,result
        cfg = call(2, "config/read", {"includeLayers": False})["config"]
        current = cfg.get(key)
        target = preset if type(preset) is int else PRESETS.get(preset)
        if preset is not None and preset not in PRESETS and not (type(target) is int and target > 0):
            raise ValueError(tr("无效的窗口值"))
        if preset is not None and current != target:
            call(3, "config/value/write", {
                "filePath": str(home / "config.toml"), "keyPath": key,
                "value": target, "mergeStrategy": "replace",
            })
            current = call(4, "config/read", {"includeLayers": False})["config"].get(key)
            if current != target:
                raise RuntimeError(tr("Codex 回读的窗口与所选值不同，请检查配置覆盖。"))
        if not details:
            return current
        if os.name != "nt" and not with_plan:
            # Older app servers can spend 15 seconds on account/read when offline.
            try:
                result = subprocess.run([binary, "login", "status"], env=env, cwd=home,
                                        stdin=subprocess.DEVNULL, capture_output=True, timeout=4)
                output = (result.stdout + result.stderr).lower()
                if result.returncode == 0:
                    if b"chatgpt" in output:
                        return current, cfg.get("model"), "chatgpt"
                    if b"api key" in output:
                        return current, cfg.get("model"), "apiKey"
            except (OSError, subprocess.TimeoutExpired):
                pass
            return current, cfg.get("model"), None
        try:
            account = call(5, "account/read", {"refreshToken": False}).get("account") or {}
        except (RuntimeError, OSError):
            account = {}
        result = current, cfg.get("model"), account.get("type")
        # Reuse the existing account read. The compact view doesn't fetch limits.
        if with_plan:
            return (*result, account.get("planType"))
        return result
    finally:
        try:process.stdin.close()
        except OSError:pass
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        reader.join(timeout=1)
        process.stdout.close()


def main():
    parser = argparse.ArgumentParser(description=tr("Codex 全局上下文开关"))
    parser.add_argument("mode", nargs="?", default="status", choices=["status", *PRESETS])
    mode = parser.parse_args().mode
    try:
        value = configure(None if mode == "status" else mode)
    except (RuntimeError, OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1
    print("model_context_window =", value if value is not None else "model default")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
