from __future__ import annotations

import json
import re

DEFECT_KINDS = ("parsing_or_gate_logic", "security_or_external_send", "data_schema_or_migration",
                "cross_repo_contract", "copy_or_terms", "regression_from_fix", "other")
RISK_CLASSES = ("parsing_or_gate_logic", "security_or_external_send", "data_schema_or_migration",
                "cross_repo_contract", "none")
SIZES = ("S", "M", "L")
REVIEWS = ("full", "recheck", "spec")
REVIEW_VERDICTS = ("pass", "fail")
DEFECTS_MAX = 20
REPRO_MAX = 1000
BLOCK_MAX = 65536
REASON_MAX = 200
COVERS_MAX = 40
TEST_NAME_MAX = 200
SPEC_PATH_MAX = 300
TEST_SUFFIXES = (".py", ".mjs", ".cjs", ".js", ".ts")
REVIEW_KEYS = ("package", "pr", "spec", "review", "verdict", "defects", "head", "covers")
ROUTING_KEYS = ("risk_class", "ci_only", "size")
DEFECT_KEYS = ("id", "kind", "repro", "not_testable")

_PACKAGE = re.compile(r"[A-Z][A-Z0-9]{0,9}-\d{1,9}")
_PR = re.compile(r"([A-Za-z0-9_.-]{1,100})/([A-Za-z0-9_.-]{1,100})#(\d{1,9})")
_PR_URL = re.compile(r"https://github\.com/([A-Za-z0-9_.-]{1,100})/([A-Za-z0-9_.-]{1,100})/pull/(\d{1,9})/?")
_DEFECT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,31}")
_SHA = re.compile(r"[0-9a-f]{7,40}")
_TEST_PATH = re.compile(r"[\w.-]+(?:/[\w.-]+)*")
_REPRO_REF = re.compile(r"[\w./-]+\.(?:py|mjs|cjs|js|ts|sh)\b|\btest_\w+|::\w")
_REVIEW_BLOCK = re.compile(r"^(`{3,}|~{3,})[ \t]*review:?[ \t]*\n(.*?)\n[ \t]*\1[ \t]*$", re.M | re.S)
_ROUTING_LINE = re.compile(r"^[ \t>*-]*routing:[ \t]*(.+)$", re.M | re.I)
_PAIR = re.compile(r"([a-z_]+)=([A-Za-z_]+)")
_BOOL = {"true": True, "yes": True, "false": False, "no": False}


def _line(text: str) -> str:
    return " ".join("".join(ch if ch.isprintable() else " " for ch in text).split())


def _pr(value) -> str:
    if not isinstance(value, str):
        return ""
    m = _PR.fullmatch(value.strip()) or _PR_URL.fullmatch(value.strip())
    return f"{m.group(1)}/{m.group(2)}#{m.group(3)}" if m else ""


def _spec(value) -> str:
    if not isinstance(value, str) or len(value) > SPEC_PATH_MAX or not value.endswith(".md"):
        return ""
    if value.rsplit("/", 1)[-1] == ".md" or any(ch.isspace() or not ch.isprintable() for ch in value):
        return ""
    return value


def _extra(value: dict, keys: tuple[str, ...]) -> list[str]:
    return sorted(str(k) for k in value if k not in keys)


def covering_test(value) -> tuple[str, str] | None:
    if not isinstance(value, str) or "::" not in value:
        return None
    path, name = value.split("::", 1)
    if (not _TEST_PATH.fullmatch(path) or not path.endswith(TEST_SUFFIXES)
            or any(part in ("", ".", "..") for part in path.split("/"))):
        return None
    if not name.strip() or name != name.strip() or len(name) > TEST_NAME_MAX or not name.isprintable():
        return None
    return path, name


def _reason(value) -> str:
    if not isinstance(value, str) or "\n" in value or "\r" in value:
        return ""
    line = _line(value)
    return line if len(line) <= REASON_MAX else ""


def _covers(value) -> tuple[dict | None, str]:
    if not isinstance(value, dict) or len(value) > COVERS_MAX:
        return None, f"review.covers maps at most {COVERS_MAX} defect ids to path::test_name"
    out = {}
    for ident, spec in value.items():
        if not isinstance(ident, str) or not _DEFECT_ID.fullmatch(ident):
            return None, "review.covers keys are defect ids"
        if covering_test(spec) is None:
            return None, (f"review.covers.{ident} is the test file path in the repository, ::, and the test name "
                          f"(for example tests/test_x.py::test_y); the file ends in {', '.join(TEST_SUFFIXES)}")
        out[ident] = spec
    return out, ""


def _defect(value, at: int) -> tuple[dict | None, str]:
    where = f"defects[{at}]"
    if not isinstance(value, dict):
        return None, f"{where} is an object with id, kind and repro"
    extra = _extra(value, DEFECT_KEYS)
    if extra:
        return None, f"{where} has unknown keys: {', '.join(extra)}"
    ident, kind, repro = value.get("id"), value.get("kind"), value.get("repro")
    if not isinstance(ident, str) or not _DEFECT_ID.fullmatch(ident):
        return None, f"{where}.id is a short id of letters, digits, dot, dash or underscore (at most 32)"
    if kind not in DEFECT_KINDS:
        return None, f"{where}.kind is one of {', '.join(DEFECT_KINDS)}"
    if not isinstance(repro, str) or not _line(repro):
        return None, f"{where}.repro is the reproduction as a non-empty string"
    repro = _line(repro)
    if len(repro) > REPRO_MAX:
        return None, f"{where}.repro is at most {REPRO_MAX} characters"
    out = {"id": ident, "kind": kind, "repro": repro}
    if "not_testable" in value:
        reason = _reason(value["not_testable"])
        if not reason:
            return None, f"{where}.not_testable is a one-line reason of at most {REASON_MAX} characters"
        out["not_testable"] = reason
    return out, ""


def review(value) -> tuple[dict | None, str]:
    if not isinstance(value, dict):
        return None, "review is an object"
    extra = _extra(value, REVIEW_KEYS + ("defect_kinds",))
    if extra:
        return None, f"review has unknown keys: {', '.join(extra)}"
    package = value.get("package")
    if not isinstance(package, str) or not _PACKAGE.fullmatch(package.strip()):
        return None, "review.package is the Linear issue key, such as VIN-123"
    if value.get("review") not in REVIEWS:
        return None, f"review.review is one of {', '.join(REVIEWS)}"
    pr = spec = ""
    if value["review"] == "spec":
        if "pr" in value or "covers" in value:
            return None, "a spec review names spec and head, not pr or covers"
        spec = _spec(value.get("spec"))
        if not spec:
            return None, (f"review.spec is the spec file path, ending in .md, at most {SPEC_PATH_MAX} characters, "
                          "with no whitespace")
        if "head" not in value:
            return None, "a spec review names head, the commit the spec was read against"
    else:
        if "spec" in value:
            return None, "a full or recheck review names pr, not spec; a spec check is review spec"
        pr = _pr(value.get("pr"))
        if not pr:
            return None, "review.pr is owner/repo#number or the pull request URL"
    if value.get("verdict") not in REVIEW_VERDICTS:
        return None, f"review.verdict is one of {', '.join(REVIEW_VERDICTS)}"
    head = value.get("head")
    if "head" in value and (not isinstance(head, str) or not _SHA.fullmatch(head.strip().lower())):
        return None, "review.head is the commit sha the review saw (7 to 40 hex digits)"
    covers = None
    if "covers" in value:
        covers, problem = _covers(value["covers"])
        if problem:
            return None, problem
    raw = value.get("defects", [])
    if not isinstance(raw, list):
        return None, "review.defects is a list"
    if len(raw) > DEFECTS_MAX:
        return None, f"review.defects has at most {DEFECTS_MAX} entries"
    defects = []
    for i, item in enumerate(raw):
        got, problem = _defect(item, i)
        if problem:
            return None, f"review.{problem}"
        defects.append(got)
    ids = [d["id"] for d in defects]
    if len(set(ids)) != len(ids):
        return None, "review.defects ids are unique"
    if value["verdict"] == "fail" and not defects:
        return None, "a fail review names at least one defect"
    if value["verdict"] == "pass" and defects:
        return None, "a pass review names no defects"
    kinds = list(dict.fromkeys(d["kind"] for d in defects))
    if "defect_kinds" in value and (not isinstance(value["defect_kinds"], list)
                                    or sorted(set(map(str, value["defect_kinds"]))) != sorted(kinds)):
        return None, "review.defect_kinds, when given, is the set of the defects' kinds"
    out = {"package": package.strip(), **({"spec": spec} if spec else {"pr": pr}), "review": value["review"],
           "verdict": value["verdict"], "defect_kinds": kinds, "defects": defects}
    if head is not None:
        out["head"] = head.strip().lower()
    if covers is not None:
        out["covers"] = covers
    return out, ""


def fail_problem(review: dict) -> str:
    if review.get("verdict") != "fail":
        return ""
    if not review.get("head"):
        return "a fail review names head, the commit sha it reviewed, so each defect's test can be run on it"
    spec = review.get("spec") if review.get("review") == "spec" else ""
    for i, d in enumerate(review.get("defects") or []):
        repro = d.get("repro") or ""
        if d.get("not_testable") or _REPRO_REF.search(repro) or (spec and spec in repro):
            continue
        return (f"review.defects[{i}].repro names the script path or the test that shows {d.get('id')}"
                + (f", or the spec path {spec}" if spec else "")
                + " (or the defect carries not_testable with a one-line reason)")
    return ""


def routing(value) -> tuple[dict | None, str]:
    if not isinstance(value, dict):
        return None, "routing is an object"
    extra = _extra(value, ROUTING_KEYS)
    if extra:
        return None, f"routing has unknown keys: {', '.join(extra)}"
    if value.get("risk_class") not in RISK_CLASSES:
        return None, f"routing.risk_class is one of {', '.join(RISK_CLASSES)}"
    if not isinstance(value.get("ci_only"), bool):
        return None, "routing.ci_only is true or false"
    out = {"risk_class": value["risk_class"], "ci_only": value["ci_only"]}
    if value.get("size") is not None:
        if value["size"] not in SIZES:
            return None, f"routing.size is one of {', '.join(SIZES)}"
        out["size"] = value["size"]
    return out, ""


def readable_review(value) -> dict | None:
    return review(value)[0]


def readable_routing(value) -> dict | None:
    return routing(value)[0]


def review_of(report: str) -> tuple[dict | None, str]:
    text = (report or "").replace("\r\n", "\n").replace("\r", "\n")
    blocks = _REVIEW_BLOCK.findall(text)
    if not blocks:
        return None, "no review block"
    body = blocks[-1][1]
    if len(body.encode("utf-8")) > BLOCK_MAX:
        return None, f"the review block is larger than {BLOCK_MAX} bytes"
    try:
        value = json.loads(body)
    except json.JSONDecodeError as e:
        return None, f"the review block is not valid JSON ({e.msg} at line {e.lineno})"
    except (ValueError, RecursionError) as e:
        return None, f"the review block is not valid JSON ({type(e).__name__})"
    try:
        return review(value)
    except (ValueError, TypeError, RecursionError) as e:
        return None, f"the review block could not be read ({type(e).__name__})"


def routing_of(prompt: str) -> tuple[dict | None, str]:
    lines = _ROUTING_LINE.findall(prompt or "")
    if not lines:
        return None, "no routing line"
    pairs = dict(_PAIR.findall(lines[0]))
    value: dict = {k: v for k, v in pairs.items() if k not in ("ci_only", "size")}
    if "ci_only" in pairs:
        value["ci_only"] = _BOOL.get(pairs["ci_only"].lower(), pairs["ci_only"])
    if "size" in pairs:
        value["size"] = pairs["size"].upper()
    return routing(value)
