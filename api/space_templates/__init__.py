from __future__ import annotations

import json
import re

from store import domain_hierarchy, envflag

from . import general, marketing, planning, research, software

GENERAL = general.TEMPLATE["id"]
LANGS = ("en", "ko")

JOB_BYTES = 400
SECTION_LINES = 15
PROFILE_BYTES = 2048
PROFILE_KEYS = ("applies_to", "doc_pattern", "time_basis", "lint")
PROCEDURES_MAX = 1
SERVED_BYTES = 13_312
TEMPLATE_BYTES = 680
TYPES_MAX = 12

DRAFT_ENV = "VINC_TEMPLATES_ALLOW_DRAFT"

JOB_HEADING = {"en": "## Job", "ko": "## 직무"}

TEMPLATES: dict[str, dict] = {t["id"]: t for t in (general.TEMPLATE, planning.TEMPLATE, research.TEMPLATE,
                                                          marketing.TEMPLATE, software.TEMPLATE)}

_ID = re.compile(r"[a-z][a-z0-9-]{0,39}")
_TOPIC = re.compile(r"[a-z][a-z0-9_-]*")
_PROFILE_ID = re.compile(r"concept:profile-[a-z0-9]+(?:-[a-z0-9]+)*")


def drafts_allowed() -> bool:
    return envflag.default_off(DRAFT_ENV)


def exists(template_id) -> bool:
    return isinstance(template_id, str) and template_id in TEMPLATES


def known(template_id) -> bool:
    return exists(template_id) and (not TEMPLATES[template_id]["draft"] or drafts_allowed())


def usable(template_id) -> bool:
    return known(template_id) and template_id != GENERAL


def get(template_id) -> dict:
    return TEMPLATES[template_id] if known(template_id) else TEMPLATES[GENERAL]


def listing(*, include_draft: bool = False) -> list[dict]:
    return [{"id": t["id"], "label": dict(t["label"]), "line": dict(t["line"]), "draft": bool(t["draft"])}
            for t in TEMPLATES.values() if include_draft or not t["draft"]]


def job_block(template_id, lang: str) -> str:
    text = (get(template_id).get("job") or {}).get(lang if lang in LANGS else "en") or ""
    return f"{JOB_HEADING['ko' if lang == 'ko' else 'en']}\n{text}" if text else ""


def adds_prose(template: dict) -> bool:
    return bool(template.get("topics") or template.get("section"))


def stores_graph_md(template: dict) -> bool:
    return adds_prose(template) or bool(template.get("job"))


def adds_nodes(template: dict) -> bool:
    return bool(template.get("profiles") or template.get("procedure") or template.get("types"))


def nodes_of(template: dict) -> tuple[list[dict], list[dict]]:
    procedure = template.get("procedure") or {}
    return ([*template.get("profiles", []), *procedure.get("nodes", []), *template.get("types", [])],
            list(procedure.get("edges", [])))


def problems(template: dict) -> list[str]:
    from api import space_profile
    from vinc_mcp.tools import TOOLS
    tools = {t["name"] for t in TOOLS}
    out: list[str] = []
    tid = template.get("id")
    if not isinstance(tid, str) or not _ID.fullmatch(tid):
        out.append(f"id {tid!r} is not a lowercase kebab name")
    if not isinstance(template.get("draft"), bool):
        out.append("draft is not a boolean")
    for key in ("label", "line"):
        for lang in LANGS:
            if not str((template.get(key) or {}).get(lang) or "").strip():
                out.append(f"{key} has no {lang} text")
    names = [t.get("name") for t in template.get("topics") or []]
    if len(set(names)) != len(names) or not all(isinstance(n, str) and _TOPIC.fullmatch(n) for n in names):
        out.append("topics are not unique lowercase names")
    for t in template.get("topics") or []:
        for lang in LANGS:
            if not str(t.get(lang) or "").strip():
                out.append(f"topic {t.get('name')} has no {lang} line")
    section = template.get("section")
    for lang in LANGS if section else ():
        part = (section or {}).get(lang) or {}
        if not str(part.get("title") or "").strip() or not part.get("lines"):
            out.append(f"section has no {lang} title or lines")
        elif len(part["lines"]) > SECTION_LINES:
            out.append(f"section {lang} has {len(part['lines'])} lines, at most {SECTION_LINES}")
    profiles = template.get("profiles") or []
    for node in profiles:
        props = node.get("props") if isinstance(node.get("props"), dict) else {}
        if not _PROFILE_ID.fullmatch(str(node.get("id") or "")) or node.get("type") != "concept":
            out.append(f"profile {node.get('id')} is not a concept:profile-<job> Concept")
        if domain_hierarchy.normalize(node.get("domain")) != space_profile.PROFILE_TOPIC:
            out.append(f"profile {node.get('id')} is not in topic {space_profile.PROFILE_TOPIC}")
        if not set(props) <= set(PROFILE_KEYS) or len(props) > len(PROFILE_KEYS):
            out.append(f"profile {node.get('id')} has keys outside {', '.join(PROFILE_KEYS)}")
        if len(json.dumps(props, ensure_ascii=False).encode()) > PROFILE_BYTES:
            out.append(f"profile {node.get('id')} is over {PROFILE_BYTES} bytes")
        if space_profile.written_hits(node):
            out.append(f"profile {node.get('id')} would trigger a P6 warning when written")
        applies = str(props.get("applies_to") or "").split("/")[0]
        if applies not in names:
            out.append(f"profile {node.get('id')} applies to {applies!r}, which the template does not declare")
    procedure = template.get("procedure")
    if procedure:
        kinds = [(n.get("props") or {}).get("kind") for n in procedure.get("nodes", [])]
        if kinds.count("procedure") > PROCEDURES_MAX:
            out.append(f"more than {PROCEDURES_MAX} extra procedure")
    out += type_problems(template)
    for lang in LANGS if template.get("job") else ():
        text = str((template["job"] or {}).get(lang) or "")
        if not text.strip() or len(text.encode()) > JOB_BYTES:
            out.append(f"job {lang} is empty or over {JOB_BYTES} bytes")
        for name in re.findall(r"\bvinc_[a-z_]+\b", text):
            if name not in tools:
                out.append(f"job {lang} names an unknown tool {name}")
    return out


def type_problems(template: dict) -> list[str]:
    from api import type_contract
    types = template.get("types") or []
    out: list[str] = []
    if not isinstance(types, list):
        return ["types is not a list"]
    if types and template.get("id") == GENERAL:
        out.append("general seeds no types")
    if len(types) > TYPES_MAX:
        out.append(f"{len(types)} types, at most {TYPES_MAX}")
    for node in types:
        node = node if isinstance(node, dict) else {}
        nid = str(node.get("id") or "")
        props = node.get("props") if isinstance(node.get("props"), dict) else {}
        if not type_contract.is_type_id(nid) or node.get("type") != "concept":
            out.append(f"type {nid!r} is not a concept:type.<name> Concept")
        if props.get("starter") is not True or props.get("status", "proposed") != "proposed":
            out.append(f"type {nid!r} is not marked proposed with starter: true")
    return out
