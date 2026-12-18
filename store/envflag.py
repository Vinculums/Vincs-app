from __future__ import annotations

import os
from collections.abc import Collection

TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
FALSE_VALUES = frozenset({"0", "false", "no", "off"})


def _text(value: object) -> str:
    return str(value).strip().lower()


def truthy(value: object, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = _text(value)
    if not text:
        return default
    return text in TRUE_VALUES


def truthy_strict(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    if value is None:
        return None
    text = _text(value)
    if text in TRUE_VALUES:
        return True
    if text in FALSE_VALUES:
        return False
    return None


def default_on(name: str) -> bool:
    return truthy_strict(os.environ.get(name)) is not False


def default_off(name: str) -> bool:
    return truthy(os.environ.get(name))


def strict(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    parsed = truthy_strict(raw)
    if parsed is None:
        raise ValueError(
            f"{name}={raw!r} 는 알 수 없는 값이다 — 켜려면 {'/'.join(sorted(TRUE_VALUES))}, "
            f"끄려면 {'/'.join(sorted(FALSE_VALUES))} 중 하나를 준다(대소문자·앞뒤 공백 무시). "
            f"설정하지 않으면 {'켜짐' if default else '꺼짐'}이다")
    return parsed


def one_of(name: str, allowed: Collection[str], default: str) -> str:
    value = (os.environ.get(name) or default).strip().lower()
    return value if value in allowed else default


def positive_int(name: str, default: int) -> int:
    raw = str(os.environ.get(name, "")).strip()
    try:
        return max(1, int(raw)) if raw else default
    except ValueError:
        return default
