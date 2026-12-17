"""Read only the model metadata and recent local request statistics for the widget."""
import json
from i18n import tr
import os
import re
import sqlite3
import subprocess
from datetime import datetime
from pathlib import Path
from switch_window import codex_home, codex_binary


def tokens(n):
    if n is None:
        return tr("未知")
    return f"{n // 1000}K" if n % 1000 == 0 else f"{n:,}"


_bundled = {}


def read_catalog():
    """Called on the worker so CLI startup never blocks clicks."""
    global _bundled
    try:
        process = subprocess.run([codex_binary(), "debug", "models", "--bundled"],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, timeout=5,
                                 creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        entries = json.loads(process.stdout).get("models", [])
        _bundled = {m["slug"]: m for m in entries if m.get("slug")}
    except (OSError, subprocess.TimeoutExpired, ValueError, AttributeError):
        pass
    return recent(codex_home())


def catalog(home, include_bundled=True):
    files = sorted(home.glob("models_cache*.json"), key=lambda f: f.stat().st_mtime, reverse=True)
    models = {}
    for file in files:
        try:
            data = json.loads(file.read_bytes())
            for m in data.get("models", []):
                if m.get("slug") and m.get("context_window"):
                    models.setdefault(m["slug"], m)
        except (OSError, ValueError, AttributeError):
            continue
    return {**_bundled, **models} if include_bundled else models


def chat_title(title,key):
    """Keep the request, not the attachment preamble, in the recent list."""
    text=(title or "").strip()
    pieces=re.split(r"(?i)(?:^|\s)#{1,3}\s*my request(?: for codex)?\s*[:：]",text,maxsplit=1)
    if len(pieces)>1:text=pieces[1].strip()
    if re.match(r"(?i)^#+\s*(?:files mentioned by the user|files pasted by the user|image attachment)\b",text):
        # Some old titles were already truncated before the request. Avoid
        # surfacing the user's full path or rendering a heading as the title.
        files=re.findall(r"(?i)(?:^|[\\/\s])([^\\/:*?<>|\s]+\.[a-z0-9]{1,8})(?=[:\s]|$)",text)
        names=[name for name in files if not name.startswith("codex-clipboard-")]
        text=(tr("附件 · ")+names[0]) if names else tr("含附件的对话")
    return " ".join(text.split())[:160] or (tr("未命名对话 · {}").format(key[:6]) if not title else tr("含附件的对话"))


def read_only_uri(path):
    """SQLite expects a UNC server in the path, with no URI authority."""
    uri = session_path(path).as_uri()
    if os.name == "nt" and uri.startswith("file://") and not uri.startswith("file:///"):
        uri = "file://" + uri[len("file:"):]
    return uri + "?mode=ro"


def recent(home):
    for db in sorted(home.glob("state_*.sqlite"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            conn = sqlite3.connect(read_only_uri(db), uri=True, timeout=0.35)
            try:
                rows = conn.execute("""SELECT id, title, model, rollout_path, updated_at
                    FROM threads WHERE archived=0 AND source IN ('vscode','cli','appServer','desktop')
                    ORDER BY updated_at DESC LIMIT 60""").fetchall()
                return [(key, datetime.fromtimestamp(ts).strftime("%m-%d %H:%M") + "   " +
                         chat_title(title,key), model, path)
                        for key, title, model, path, ts in rows if path]
            finally:
                conn.close()
        except (sqlite3.Error, ValueError, OSError):
            continue
    return []


_BLOCK_SIZE = 64 * 1024
_MAX_EVENT_SIZE = 1024 * 1024
_MAX_EMPTY_TURNS = 8
_TURN_HEADER = re.compile(br'"type"\s*:\s*"(?:task_started|turn_context)"')


def _reverse_blocks(stream):
    """Read a fixed snapshot backwards, keeping at most one bounded partial line."""
    end = stream.seek(0, os.SEEK_END)
    pending = b""
    oversized = False
    while end:
        size = min(end, _BLOCK_SIZE)
        end -= size
        stream.seek(end)
        chunk = stream.read(size)
        if len(chunk) != size:
            raise OSError("Rollout changed during read")
        lines = []
        parts = chunk.split(b"\n")
        for index in reversed(range(len(parts))):
            part = parts[index]
            if oversized or len(part) + len(pending) > _MAX_EVENT_SIZE:
                # Ignore oversized tool output, but still detect a turn
                # boundary anywhere in the line, even across two reads.
                if _TURN_HEADER.search(part + pending):
                    yield lines
                    return
                oversized = True
                pending = (part[:128] + pending[:128])[:128]
            else:
                pending = part + pending
            if not index and end:
                continue
            if pending and not oversized:
                lines.append(pending)
            pending = b""
            oversized = False
        yield lines


def _timestamp(event):
    try:
        return datetime.fromisoformat(event["timestamp"].replace("Z", "+00:00")).timestamp()
    except (KeyError, ValueError, TypeError, AttributeError, OSError, OverflowError):
        return None


def _events(lines):
    for line in lines:
        if not any(k in line for k in (b'"token_count"', b'"turn_context"', b'"task_started"')):
            continue
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            if _TURN_HEADER.search(line):
                yield "stop", None, None
                return
            continue
        if not isinstance(event, dict) or not isinstance(event.get("payload"), dict):
            continue
        data = event["payload"]
        if event.get("type") == "turn_context":
            yield "turn_context", data, None
        elif event.get("type") == "event_msg" and data.get("type") in ("task_started", "token_count"):
            yield data["type"], data, _timestamp(event)


def _usage(data):
    info = data.get("info")
    if not isinstance(info, dict) or not isinstance(info.get("last_token_usage"), dict):
        return None
    usage = info["last_token_usage"]
    used = usage.get("total_tokens")
    if used is None:
        inp, out = usage.get("input_tokens"), usage.get("output_tokens")
        if type(inp) is int and type(out) is int and min(inp, out) >= 0:
            used = inp + out
    window = info.get("model_context_window")
    if type(used) is not int or used <= 0 or type(window) is not int or window <= 0:
        return None
    lifetime = info.get("total_token_usage")
    total = lifetime.get("total_tokens") if isinstance(lifetime, dict) else None
    # Lifetime usage can identify a replay, never the occupied context.
    key = (total, usage) if type(total) is int and total > 0 else None
    return key, window, used


def _replayed(events, key):
    """Check the first previous request across blocks, skipping only a few empty turns."""
    empty = 0
    for kind, data, _ in events:
        if kind == "task_started":
            empty += 1
            if empty >= _MAX_EMPTY_TURNS:
                break
            continue
        if kind == "turn_context":
            continue  # A context can be repeated after the last request.
        if kind != "token_count":
            break
        previous = _usage(data)
        if previous:
            return previous[0] == key
    return False


def _current_turn(stream):
    meta, request = {}, {}
    context = key = request_turn = None
    checking = True
    pending = {}
    events = (event for lines in _reverse_blocks(stream) for event in _events(lines))
    for kind, data, stamp in events:
        if kind == "stop":
            return meta | request
        if kind == "turn_context":
            model = data.get("model")
            current = (data.get("turn_id"), model)
            if context and (not all(context) or context != current):
                return meta | request
            context = current
            if isinstance(model, str) and model:
                meta["model"] = model
            if request_turn and current[0] and request_turn != current[0]:
                return meta
            # A request before a newer context belongs to it only when
            # both surrounding contexts identify the same turn and model.
            if pending:
                request, pending = pending, {}
            continue
        if kind == "task_started":
            if context and context[0] and data.get("turn_id") and data["turn_id"] != context[0]:
                return meta | request
            if stamp is not None:
                meta["start"] = stamp
            if request_turn and data.get("turn_id") and request_turn != data["turn_id"]:
                return meta
            if request and checking and key and _replayed(events, key):
                return meta
            return meta | request
        if not checking or stamp is None:
            continue
        usage = _usage(data)
        if not usage:
            continue
        previous_key, window, used = usage
        if key and key != previous_key:
            checking = False
            continue
        # Some clients attach a turn ID to token snapshots. Never promote
        # a delayed snapshot from a different turn to an active reading.
        request_turn = request_turn or data.get("turn_id")
        key = previous_key
        checking = key is not None
        # Keep the original timestamp of a repeated positive snapshot.
        reading = dict(time=stamp, window=window, used=used)
        if context:
            pending = reading
        else:
            request = reading
    return meta | request


def session_path(value):
    """Resolve the DB and directory spellings of a Windows rollout identically."""
    path = Path(value)
    if os.name == "nt":
        text = str(path)
        # Normalize only absolute drive paths and UNC shares. Resolve after
        # normalization so parent traversal and junctions still face the same
        # sessions-root check. Other Windows device namespaces stay distinct.
        if text[:8].upper() == "\\\\?\\UNC\\":
            path = Path("\\\\" + text[8:])
        elif text.startswith("\\\\?\\") and re.match(r"^[a-zA-Z]:\\", text[4:]):
            path = Path(text[4:])
    return path.resolve()


def record(home, filename):
    if not filename:
        return {}
    try:
        path = session_path(filename)
        sessions = session_path(home / "sessions")
    except (OSError, RuntimeError, ValueError, TypeError):
        return {}
    if path.suffix != ".jsonl" or sessions not in path.parents:
        return {}
    try:
        with path.open("rb") as stream:
            return _current_turn(stream)
    except OSError:
        return {}


def custom(text, maximum):
    value = text.strip().upper().removesuffix("K").strip()
    if not maximum:
        raise ValueError(tr("暂时无法确认模型上限，请刷新后再试。"))
    if not value.isascii() or not value.isdigit() or len(value)>7 or not 1 <= int(value) <= maximum // 1000:
        raise ValueError(tr("请输入 1 到 {} 之间的整数，单位 K。").format(maximum // 1000))
    return int(value) * 1000


def usage_note(mode, model):
    if mode in ("chatgpt", "chatgptAuthTokens"):
        from costs import load_prices, plan_note
        note=plan_note(load_prices(),model)
        if note:
            return tr("ChatGPT 登录"),note+tr(" 切换窗口不扣额度。Token 节省取决于任务，可在试算页调整。")
        return tr("ChatGPT 登录"), tr("切换档位本身不扣额度。用量取决于套餐、模型和实际处理的内容，较长的历史和自动压缩可能增加用量。")
    if mode != "apiKey":
        return tr("额度说明"), tr("暂时无法确认登录方式。实际用量以当前套餐或 API 账单为准。")
    try:
        text = json.loads(Path(__file__).with_name("rates.json").read_bytes()).get(model)
        if isinstance(text, str) and text.strip():
            return tr("API 密钥 · ") + model, tr(text)
    except (OSError, ValueError, AttributeError):
        pass
    return tr("API 密钥"), tr("费率随模型和单次实际输入量变化。请查阅该模型的官方定价。")


def status(value, model, mode, selection, conversations, *, display=False):
    home = codex_home()
    row = next((r for r in conversations if r[0] == selection), None)
    rec = record(home, row[3]) if row else {}
    slug = rec.get("model") or (row and row[2]) or model or ""
    meta = catalog(home).get(slug, {})
    default = meta.get("context_window")
    maximum = meta.get("max_context_window")
    percent = meta.get("effective_context_window_percent")
    raw = value if value is not None else default
    expected = min(raw, maximum or raw) * percent // 100 if raw and percent else None
    actual, used = rec.get("window"), rec.get("used")
    try:
        changed = (home / "config.toml").stat().st_mtime
    except OSError:
        changed = 0
    label = tr("等待新请求")
    if actual:
        if not rec.get("start") or rec["start"] < changed or rec["time"] < rec["start"]:
            label = tr("上次记录 · 待新请求")
        elif expected:
            label = tr("已生效") if actual == expected else tr("与预计值不同")
        else:
            label = tr("已有记录")
    detail = tr("在所选对话发一条消息后刷新，即可核对实际窗口。")
    ratio = 0
    if actual:
        stamp = datetime.fromtimestamp(rec["time"]).strftime("%m-%d %H:%M")
        detail = tr("{}   实际窗口 {}").format(stamp,tokens(actual))
        if isinstance(used,int) and used>=0:
            ratio = min(1, used / actual)
            detail += tr("   ·   已用 {}  ({})").format(tokens(used),format(ratio,".1%"))
    if not row:
        detail = tr("暂无可读的本地对话记录。")
        label = tr("未核对")
    limits = tr("默认 {}   ·   上限 {}   ·   预计可用 {}").format(tokens(default),tokens(maximum),tokens(expected))
    if value and maximum and value > maximum:
        limits = tr("全局档位超过模型上限 {}，预计可用 {}").format(tokens(maximum),tokens(expected))
    if display:
        amount = tr("等待新请求")
        caption = detail
        if actual:
            amount = tr("实际窗口  {}").format(tokens(actual))
            caption = tr("最近请求  ") + stamp
            if isinstance(used, int) and used >= 0:
                amount = tr("已用 {}  /  {}").format(tokens(used),tokens(actual))
        return {
            "slug": slug,
            "model": meta.get("display_name") or slug or tr("未知模型"),
            "maximum": maximum,
            "values": [tokens(n) for n in (default, maximum, expected)],
            "warning": limits if value and maximum and value > maximum else "",
            "verification": label, "amount": amount, "caption": caption, "ratio": ratio,
            "percent": f"{ratio:.1%}" if actual and isinstance(used, int) else "",
            "billing": usage_note(mode, slug)
        }
    return (meta.get("display_name") or slug or tr("未知模型"), maximum, limits, label,
            detail, ratio, *usage_note(mode, slug))


def landscape(width, height, base=(14,45,47)):
    """Draw a scaled dusk skyline in RGB for both Tk and GTK."""
    import math
    import random
    rand = random.Random(47)
    def blend(a, b, t):
        return tuple(round(x+(y-x)*t) for x,y in zip(a,b))
    sky = [blend((20,65,70),(250,202,136),min(1,(y/height*1.43)**1.6)) for y in range(height)]
    pixels = bytearray(width*height*3)
    stars = {rand.randrange(width):rand.randrange(max(1,height//3)) for _ in range(35)}
    trees = {}
    for _ in range(68):
        center = rand.uniform(0,232)
        size = rand.uniform(3,18)*(1+max(0,center-194)/45)
        for x in range(max(0,int((center-size*.22)*width/232)),min(width,int((center+size*.22)*width/232)+1)):
            trees[x]=max(trees.get(x,0),size-abs(x*232/width-center)*4.6+rand.uniform(-1,1))
    for x in range(width):
        u = x*232/width
        fade = min(1,u/105,(232-u)/54)
        fade *= fade*(3-2*fade)
        dx = (x-width*.637)/height
        ridge = 55+7*math.sin(u*.11)+4*math.sin(u*.179)+1.2*math.sin(u*.51)
        far = 64+11*math.cos(u*.052)+5*math.sin(u*.121)+rand.uniform(-.8,.8)
        near = 76+12*math.sin(u*.035+2.3)+2*math.sin(u*.12)+rand.uniform(-1,1)
        forest = 94+13*math.cos(u*.045)-max(0,u-184)*.36-trees.get(x,0)
        for y in range(height):
            v = y*104/height
            if v >= forest: color=base
            elif v >= near: color=(22,72,72)
            elif v >= far: color=(52,104,100)
            elif v >= ridge: color=(104,143,130)
            else:
                d = dx*dx+(y/height-.387)**2
                if d < .029+.19/height: color=blend((255,228,164),blend(sky[y],(255,191,117),.24),max(0,min(1,.5+(d-.029)*height/.38)))
                elif stars.get(x)==y: color=(233,237,206)
                else: color=blend(sky[y],(255,191,117),.31*math.exp(-d*9))
            if v<17: color=blend(base,color,v/17)
            i=3*(y*width+x)
            pixels[i:i+3]=bytes(blend(base,color,fade) if fade<1 else color)
    return bytes(pixels)
