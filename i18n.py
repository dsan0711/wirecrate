from __future__ import annotations

import locale
import sys

from lang_data import LANGS, NAMES, THOUSANDS

EN = LANGS["en"]
_current = "en"
_strings: dict[str, str] = dict(EN)


def available() -> list[tuple[str, str, str]]:
    items = [(c, *NAMES.get(c, (c, c))) for c in LANGS]
    return sorted(items, key=lambda x: (x[0] != "en", x[1].lower()))


def set_language(code: str) -> None:
    global _current, _strings
    code = (code or "en").lower().replace("-", "_")
    if code not in LANGS:
        code = code.split("_")[0]
        if code not in LANGS:
            code = "en"
    _current = code
    _strings = dict(EN)
    _strings.update(LANGS[code])


def current() -> str:
    return _current


def thousands() -> str:
    return THOUSANDS.get(_current, ",")


def T(key: str, **kw) -> str:
    text = _strings.get(key) or EN.get(key) or key
    if kw:
        try:
            return text.format(**kw)
        except (KeyError, IndexError, ValueError):
            try:
                return EN.get(key, key).format(**kw)
            except (KeyError, IndexError, ValueError):
                return text
    return text


def detect_language() -> str:
    code = ""
    if sys.platform == "win32":
        try:
            import ctypes
            lcid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            code = locale.windows_locale.get(lcid, "")
        except Exception:
            code = ""
    if not code:
        try:
            code = locale.getlocale()[0] or ""
        except ValueError:
            code = ""
    base = code.replace("-", "_").lower().split("_")[0]
    return base if base in LANGS else "en"
