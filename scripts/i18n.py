"""Only local preferences are read here. The CLI defaults to Chinese for compatibility."""
import os
from pathlib import Path

from ui_en import EN

_language = "zh"


def settings_dir():
    root = os.getenv("LOCALAPPDATA") or os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(root) / "CodexContextWindow"


def language():
    return _language


def set_language(code, *, save=False):
    global _language
    if code not in ("zh", "en"):
        raise ValueError("Unsupported language")
    if save:
        path = settings_dir() / "language.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(code, encoding="utf8")
    _language = code


def startup_language(locale_name):
    try:
        value = (settings_dir() / "language.txt").read_text(encoding="utf8").strip()
        if value in ("zh", "en"):
            return value
    except (OSError, UnicodeError):
        pass
    return "zh" if locale_name.lower().startswith("zh") else "en"


def tr(key):
    if _language == "zh":
        return key
    if key in EN:
        return EN[key]
    from cost_en import EN as usage_strings
    return usage_strings.get(key, key)
