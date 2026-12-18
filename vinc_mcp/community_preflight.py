from __future__ import annotations

import base64
import re
import zipfile
import zlib

from . import packfile
from .role_contract import REQUIRED_GATES

_PATH = re.compile(r"""(?:^|[\s"'`(=:{\[])(?:~/|\.\.?/|/(?:Users|home|private|tmp|var|opt)/|[A-Za-z]:\\)""")
_SECRET = re.compile(
    r"\b(?:sk|rk|pk)[-_][A-Za-z0-9_-]{16,}\b|\bAKIA[0-9A-Z]{16}\b|\bgh[pousr]_[A-Za-z0-9]{20,}"
    r"|\bxox[baprs]-[A-Za-z0-9-]{10,}|(?:api[_-]?key|secret|password)\s*[:=]\s*['\"]?[A-Za-z0-9_\-]{8,}"
    r"|Bearer\s+[A-Za-z0-9._\-]{20,}",
    re.IGNORECASE)
_PII = re.compile(r"\b\d{6}-[1-4]\d{6}\b|\b\d{3}-\d{2}-\d{4}\b")
_VIN_ISSUE = re.compile(r"\bVIN-\d+\b")
_PRIVATE = re.compile(r"^(?:episode|decision):\S+$|^record:(?!eval-card-)\S+$")
_EVAL_CARD_ID = re.compile(r"^record:eval-card-\S+$")
_ID_KEYS = frozenset({
    "id", "from", "to", "hands_to", "receives_from",
    "works_beside", "returns_to", "receives_returns_from", "procedures",
})


def _hit(value, in_eval: bool = False, allowed_decisions: set[str] | frozenset[str] = frozenset(),
         *, allow_eval_key: bool = True, allow_pack: bool = False, id_field: bool = False):
    if isinstance(value, str):
        if _PATH.search(value):
            return "local_path"
        if _SECRET.search(value) or _PII.search(value):
            return "secret"
        if _VIN_ISSUE.search(value):
            return "internal_issue"
        s = value.strip()
        if id_field and s.startswith(("episode:", "decision:", "record:")):
            if value == s and s.startswith("decision:") and s in allowed_decisions and not any(ch.isspace() or ch in "/\\" for ch in s):
                return None
            if value == s and in_eval and _EVAL_CARD_ID.fullmatch(s):
                return None
            return "private_node"
        if _PRIVATE.fullmatch(s):
            if not in_eval and value == s and s.startswith("decision:") and s in allowed_decisions:
                return None
            return "private_node"
        return None
    if isinstance(value, list):
        for item in value:
            found = _hit(item, in_eval, allowed_decisions,
                         allow_eval_key=False, allow_pack=False, id_field=id_field)
            if found:
                return found
        return None
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, str):
                key_hit = _hit(key, False, allowed_decisions,
                               allow_eval_key=False, allow_pack=False, id_field=False)
                if key_hit:
                    return key_hit
            if key == "source" and isinstance(item, str) and ("/" in item or "\\" in item or item.startswith(("~", "."))):
                return "source"
            child_eval = in_eval or (allow_eval_key and key == "evalCards")
            child_eval_key = allow_pack and key == "pack"
            child_id_field = key in _ID_KEYS or (key == "role" and isinstance(item, str))
            found = _hit(item, child_eval, allowed_decisions,
                         allow_eval_key=child_eval_key, allow_pack=False, id_field=child_id_field)
            if found:
                return found
    return None


def _has_core_gates(node: dict) -> bool:
    props = node.get("props")
    if not isinstance(props, dict):
        return False
    gates = props.get("gates")
    if not isinstance(gates, list):
        return False
    seen: dict[str, str] = {}
    for gate in gates:
        if not isinstance(gate, dict):
            return False
        check = gate.get("check")
        if not isinstance(check, dict) or not isinstance(check.get("type"), str):
            return False
        kind = check["type"]
        on_fail = gate.get("on_fail")
        if not isinstance(on_fail, str):
            return False
        if kind in REQUIRED_GATES:
            if set(check) != {"type"} or on_fail != REQUIRED_GATES[kind]:
                return False
            seen[kind] = on_fail
    return seen == REQUIRED_GATES


def problem(value):
    return _hit(value, False)


def pack_problem(payload):
    pack = payload.get("pack") if isinstance(payload, dict) else None
    scanned = payload
    if isinstance(pack, dict) and pack.get("encoding") == "base64":
        content = pack.get("content")
        if not isinstance(content, str):
            return "invalid_pack"
        try:
            decoded = packfile.from_bytes(base64.b64decode(content, validate=True))
        except (ValueError, TypeError, KeyError, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError):
            return "invalid_pack"
        if not isinstance(decoded, dict):
            return "invalid_pack"
        pack = decoded
        scanned = {**payload, "pack": pack}
    if isinstance(pack, dict) and (
            bool(pack.get("documents"))
            or (isinstance(pack.get("fragment"), dict) and bool(pack["fragment"].get("documents")))):
        return "documents_not_allowed"
    frag = pack.get("fragment") if isinstance(pack, dict) and isinstance(pack.get("fragment"), dict) else {}
    nodes = frag.get("nodes") if isinstance(frag.get("nodes"), list) else []
    declared_decisions = set()
    for node in nodes:
        if isinstance(node, dict) and isinstance(node.get("id"), str):
            raw_id = node["id"]
            nid = raw_id.strip()
            if raw_id == nid and nid.startswith("decision:") and not any(ch.isspace() or ch in "/\\" for ch in nid):
                declared_decisions.add(nid)
    found = _hit(scanned, False, allowed_decisions=declared_decisions, allow_eval_key=True, allow_pack=True)
    if found:
        return found
    for node in nodes:
        if isinstance(node, dict) and isinstance(node.get("id"), str) and node["id"].strip().startswith("concept:agent-"):
            if not _has_core_gates(node):
                return "missing_core_gates"
    return None
