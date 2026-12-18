# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import secrets
from pathlib import Path

_ARGON2_TIME_COST = 3
_ARGON2_MEMORY_COST = 64 * 1024
_ARGON2_PARALLELISM = 4

_CRED_KIND = "vinc/local-credential"


class AuthUnavailable(RuntimeError):
    pass


def _argon2():
    try:
        from argon2 import PasswordHasher, Type
    except ImportError as exc:
        raise AuthUnavailable(
            "argon2id 자격에는 'vinc[server]' extra 가 필요하다 "
            "(pip install argon2-cffi). 코어·조회는 이것 없이 동작한다."
        ) from exc
    return PasswordHasher(time_cost=_ARGON2_TIME_COST, memory_cost=_ARGON2_MEMORY_COST,
                          parallelism=_ARGON2_PARALLELISM, type=Type.ID)


def create_profile(passphrase: str, *, path: str | Path, force: bool = False) -> dict:
    p = Path(path)
    if p.exists() and not force:
        raise FileExistsError(f"자격 파일 이미 존재: {p} (재설정은 force=True)")
    if not passphrase:
        raise ValueError("빈 패스프레이즈 금지")
    ph = _argon2()
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = {"kind": _CRED_KIND, "algo": "argon2id", "hash": ph.hash(passphrase)}
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        p.chmod(0o600)
    except OSError:
        pass
    return {"created": str(p), "algo": "argon2id"}


def verify_passphrase(passphrase: str, *, path: str | Path) -> bool:
    p = Path(path)
    if not p.exists():
        return False
    from argon2.exceptions import VerifyMismatchError
    ph = _argon2()
    try:
        stored = json.loads(p.read_text(encoding="utf-8")).get("hash", "")
    except (OSError, ValueError):
        return False
    try:
        return bool(ph.verify(stored, passphrase))
    except VerifyMismatchError:
        return False
    except Exception:   # noqa: BLE001 - 손상 해시 등은 인증 실패로 취급
        return False


def issue_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


class SessionAuth:

    def __init__(self, token: str | None = None):
        self.token = token or issue_token()

    def check_header(self, header_value: str | None) -> bool:
        if not header_value:
            return False
        parts = header_value.split(None, 1)
        if len(parts) != 2 or parts[0].lower() != "bearer":
            return False
        return secrets.compare_digest(parts[1], self.token)
