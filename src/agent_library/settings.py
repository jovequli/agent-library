"""Settings in ``<home>/settings.json``: the interface language, automatic backups and the model endpoint.

``load`` never fails: a missing file gives the defaults; an unreadable or invalid file, or an invalid value,
gives the default for what is invalid, with a line in ``"warnings"``. Unknown keys are ignored. ``save``
checks every value it is given, keeps the saved values it is not given, writes atomically and keeps the file
private (mode ``0o600`` where supported), because it can hold the endpoint's API key. It never overwrites a file it
cannot read: that file is kept as ``settings.json.bak-<time>`` first. Error and warning texts never quote a value.
"""
from __future__ import annotations

import copy
import json
import os
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from .core import atomic_write

FILE = "settings.json"
LANGUAGES = ("en", "zh-CN")
DETAILS = ("fast", "balanced", "full")  # how much the model endpoint reads (endpoint.DETAILS)
DEFAULTS = {
    "ui": {"language": "en"},
    "backup": {"enabled": False, "locations": [], "keep": 5},
    # A local model may need minutes per request (≈ 3 min for a 50k-token chunk), so a request may take 15 minutes.
    "endpoint": {"enabled": False, "base_url": "", "model": "", "api_key": "", "max_context_tokens": 32768,
                 "allow_remote": False, "timeout_seconds": 900, "detail": "balanced"},
}


def _flag(value):
    if not isinstance(value, bool):
        raise ValueError("must be true or false")
    return value


def _whole(low: int, high: int):
    def check(value):
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise ValueError(f"must be a whole number from {low:,} to {high:,}")
        return value
    return check


def _line(value):
    if not isinstance(value, str) or len(value) > 1000 or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("must be one line of text")
    return value.strip()


def _language(value):
    if value not in LANGUAGES:
        raise ValueError("must be " + " or ".join(LANGUAGES))
    return value


def _detail(value):
    if value not in DETAILS:
        raise ValueError("must be " + ", ".join(DETAILS[:-1]) + " or " + DETAILS[-1])
    return value


def _locations(value):
    if not isinstance(value, list) or not all(isinstance(path, str) and path and "\0" not in path and os.path.isabs(path)
                                              for path in value):
        raise ValueError("must be a list of absolute folder paths")
    return list(value)


def _base_url(value):
    value = _line(value)
    if not value:
        return ""
    try:
        parts = urlsplit(value)
        parts.port  # a bad port raises ValueError
    except ValueError:
        raise ValueError("must be an http:// or https:// address") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("must be an http:// or https:// address")
    if "@" in parts.netloc or parts.query or parts.fragment:
        raise ValueError("must be a plain address, without a user name, password, query or fragment (put the key in endpoint.api_key)")
    return value.rstrip("/")


CHECKS = {
    "ui": {"language": _language},
    "backup": {"enabled": _flag, "locations": _locations, "keep": _whole(1, 100)},
    "endpoint": {"enabled": _flag, "base_url": _base_url, "model": _line, "api_key": _line,
                 "max_context_tokens": _whole(4096, 4_194_304), "allow_remote": _flag, "timeout_seconds": _whole(1, 86_400),
                 "detail": _detail},
}


def load(home: Path) -> dict:
    """The settings (every key of ``DEFAULTS``) plus ``"warnings"``: what was invalid and replaced by its default."""
    try:
        value = json.loads((Path(home) / FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        value = {}
    except (OSError, ValueError):
        return {**_merge(DEFAULTS, {}), "warnings": [f"{FILE} could not be read as JSON; the defaults are used."]}
    if not isinstance(value, dict):
        return {**_merge(DEFAULTS, {}), "warnings": [f"{FILE} does not hold a settings object; the defaults are used."]}
    cleaned, warnings = _clean(value, strict=False)
    return {**_merge(DEFAULTS, cleaned), "warnings": warnings}


def save(home: Path, value: dict) -> dict:
    """Check ``value`` (any part of the settings), merge it into the saved settings and write them; return them.

    Raises ``ValueError`` for an invalid value; the file is then unchanged. A settings file that cannot be read
    (not JSON, or not an object) is moved to ``settings.json.bak-<YYYYmmdd-HHMMSS>`` first, never overwritten; the
    result then has ``"warnings"`` saying so."""
    if not isinstance(value, dict):
        raise ValueError("Settings must be an object.")
    cleaned, _ = _clean(value, strict=True)
    path = Path(home) / FILE
    warnings = [f"{FILE} could not be read, so it was kept as {kept.name}; a new {FILE} was written."
                for kept in [_keep_unreadable(path)] if kept is not None]
    current = {name: part for name, part in load(home).items() if name != "warnings"}
    result = _merge(current, cleaned)
    atomic_write(path, (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))  # a 0o600 temporary file
    os.chmod(path, 0o600)
    return {**result, "warnings": warnings} if warnings else result


def _keep_unreadable(path: Path) -> Path | None:
    """Move a settings file that cannot be read as a settings object aside (``<file>.bak-<time>``); return its new path."""
    try:
        readable = isinstance(json.loads(path.read_text(encoding="utf-8")), dict)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        readable = False
    if readable:
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    for number in range(1, 1000):
        kept = path.with_name(f"{path.name}.bak-{stamp}" + (f"-{number}" if number > 1 else ""))
        if not os.path.lexists(kept):
            os.replace(path, kept)  # keeps its content and its private mode
            return kept
    raise ValueError(f"{FILE} could not be read, and too many backups of it exist; move it away first.")


def public(value: dict) -> dict:
    """Settings to show: without the API key, with ``endpoint.api_key_set`` instead."""
    shown = {name: part for name, part in value["endpoint"].items() if name != "api_key"}
    return {**value, "endpoint": {**shown, "api_key_set": bool(value["endpoint"].get("api_key"))}}


def endpoint(config: dict) -> dict:
    """An endpoint section (``load(home)["endpoint"]``) checked like ``save``, with defaults for missing keys."""
    if not isinstance(config, dict):
        raise ValueError("The endpoint settings must be an object.")
    cleaned, _ = _clean({"endpoint": config}, strict=True)
    return {**DEFAULTS["endpoint"], **cleaned.get("endpoint", {})}


def _clean(value: dict, *, strict: bool) -> tuple[dict, list[str]]:
    """(the known keys of ``value`` that are valid, cleaned; warnings). ``strict`` raises at the first invalid one."""
    cleaned, warnings = {}, []

    def problem(name, reason):
        if strict:
            raise ValueError(f"Setting {name} {reason}.")
        warnings.append(f"{FILE}: {name} {reason}; the default is used.")

    for section, checks in CHECKS.items():
        part = value.get(section, {})
        if not isinstance(part, dict):
            problem(section, "must be an object")
            continue
        for key, check in checks.items():
            if key in part:
                try:
                    cleaned.setdefault(section, {})[key] = check(part[key])
                except ValueError as exc:
                    problem(f"{section}.{key}", str(exc))
    return cleaned, warnings


def _merge(base: dict, update: dict) -> dict:
    return {section: {**part, **update.get(section, {})} for section, part in copy.deepcopy(base).items()}
