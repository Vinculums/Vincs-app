from __future__ import annotations

import hashlib
import itertools
import json
import math
import re
from dataclasses import dataclass, field
from typing import Any

FORMAT = "2025.10"
ROLE_SET = "set"
MAX_TEXT_BYTES = 4 * 1024 * 1024
MAX_PROPS_CHARS = 500_000
MAX_ONE_LINER = 400
MAX_PROFILES = 256
SEP = "\x1f"

UNSUPPORTED_FEATURE = "unsupported_dtcg_feature"
UNSUPPORTED_RESOLVER = "unsupported_resolver_feature"
INVALID = "invalid_dtcg"
NO_SET = "no_token_set"
AMBIGUOUS_SET = "ambiguous_token_set"
INCONSISTENT_SET = "inconsistent_token_set"
TOO_LARGE = "dtcg_too_large"

_WHOLE_ALIAS = re.compile(r"\{([^{}]+)\}")
_ANY_ALIAS = re.compile(r"\{[^{}]*\}")
_PREFIX = re.compile(r"[a-z0-9]+(?:[._-][a-z0-9]+)*")
_RESOLVER_KEYS = ("version", "name", "description", "sets", "modifiers", "resolutionOrder", "$schema", "$defs")
_ORDER_REF = re.compile(r"#/(sets|modifiers)/([^/]+)")
_SET_REF = re.compile(r"#/sets/([^/]+)")
_MODIFIER_REF = re.compile(r"#/modifiers/([^/]+)")
_KNOWN_META = {"$description": str, "$extensions": dict, "$deprecated": (bool, str)}
_REFUSED_KEYS = {
    "$extends": "group $extends (group inheritance)",
    "$root": "group $root (root token of a group)",
    "$ref": "JSON Pointer $ref reference",
}


class DtcgError(ValueError):
    def __init__(self, code: str, note: str, *, file: str = "", line: int = 0, feature: str = ""):
        super().__init__(note)
        self.code = code
        self.note = note
        self.file = file
        self.line = line
        self.feature = feature

    def body(self) -> dict:
        out: dict = {"executed": False, "error": self.code, "note": self.note}
        if self.feature:
            out["feature"] = self.feature
        if self.file:
            out["file"] = self.file
        if self.line:
            out["line"] = self.line
        return out


def _holds_value(value: Any) -> bool:
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            if "$value" in item:
                return True
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return False


def _where(file: str, line: int) -> str:
    return f"{file}:L{line}" if line else file


def _refuse(code: str, file: str, line: int, feature: str, advice: str, *, spec_valid: bool = True) -> DtcgError:
    verdict = "is valid DTCG 2025.10 but unsupported by Vinc" if spec_valid else "is unsupported by Vinc"
    return DtcgError(code, f"{_where(file, line)}: {feature} {verdict}. {advice}",
                     file=file, line=line, feature=feature)


def _invalid(file: str, line: int, message: str) -> DtcgError:
    return DtcgError(INVALID, f"{_where(file, line)}: {message}", file=file, line=line)


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def safe_name(name: Any) -> bool:
    if not isinstance(name, str) or not name or len(name) > 255:
        return False
    if name.startswith("/") or "\\" in name or ":" in name or "#" in name:
        return False
    if any(ord(ch) < 32 for ch in name):
        return False
    return all(part not in ("", ".", "..") for part in name.split("/"))


def _esc(key: Any) -> str:
    return str(key).replace("~", "~0").replace("/", "~1")


def order_hints(value: Any, base: str = "") -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    stack = [(value, base)]
    while stack:
        item, ptr = stack.pop()
        if isinstance(item, dict):
            keys = list(item)
            if keys != sorted(keys):
                out[ptr] = keys
            stack.extend((child, ptr + "/" + _esc(key)) for key, child in item.items())
        elif isinstance(item, list):
            stack.extend((child, f"{ptr}/{i}") for i, child in enumerate(item))
    return out


def ordered(value: Any, hints: dict | None, base: str = "") -> Any:
    hints = hints or {}
    if isinstance(value, dict):
        hint = hints.get(base)
        first = [k for k in hint if k in value] if isinstance(hint, list) else []
        taken = set(first)
        keys = first + sorted(k for k in value if k not in taken)
        return {k: ordered(value[k], hints, base + "/" + _esc(k)) for k in keys}
    if isinstance(value, list):
        return [ordered(child, hints, f"{base}/{i}") for i, child in enumerate(value)]
    return value


def same(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if isinstance(a, dict):
        return (isinstance(b, dict) and list(a) == list(b)
                and all(same(a[k], b[k]) for k in a))
    if isinstance(a, list):
        return isinstance(b, list) and len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return type(a) is type(b) and a == b


class _Scan:
    def __init__(self, text: str):
        self.t = text
        self.i = 0
        self.line = 1
        self.pos: dict[tuple, int] = {}
        self.dup: tuple[tuple, int] | None = None

    def ws(self) -> None:
        t, n = self.t, len(self.t)
        while self.i < n:
            c = t[self.i]
            if c == "\n":
                self.line += 1
            elif c not in " \t\r":
                break
            self.i += 1

    def string(self) -> str:
        t, start = self.t, self.i
        self.i += 1
        while t[self.i] != '"':
            self.i += 2 if t[self.i] == "\\" else 1
        self.i += 1
        return json.loads(t[start:self.i])

    def value(self, path: tuple) -> None:
        self.ws()
        c = self.t[self.i]
        if c == "{":
            self.obj(path)
        elif c == "[":
            self.arr(path)
        elif c == '"':
            self.string()
        else:
            n = len(self.t)
            while self.i < n and self.t[self.i] not in ",}] \t\r\n":
                self.i += 1

    def obj(self, path: tuple) -> None:
        self.i += 1
        self.ws()
        if self.t[self.i] == "}":
            self.i += 1
            return
        seen: set[str] = set()
        while True:
            self.ws()
            line = self.line
            key = self.string()
            if key in seen and self.dup is None:
                self.dup = (path + (key,), line)
            seen.add(key)
            self.pos[path + (key,)] = line
            self.ws()
            self.i += 1
            self.value(path + (key,))
            self.ws()
            c = self.t[self.i]
            self.i += 1
            if c == "}":
                return

    def arr(self, path: tuple) -> None:
        self.i += 1
        self.ws()
        if self.t[self.i] == "]":
            self.i += 1
            return
        index = 0
        while True:
            self.ws()
            self.pos[path + (index,)] = self.line
            self.value(path + (index,))
            index += 1
            self.ws()
            c = self.t[self.i]
            self.i += 1
            if c == "]":
                return


def _no_constant(name: str):
    raise ValueError(f"{name} is not valid JSON")


def _finite(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("number out of range")
    return value


def _text_problem(text: str) -> str:
    if SEP in text:
        return "U+001F is reserved and cannot appear in a name or value"
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return "a lone surrogate is not valid Unicode text"
    return ""


def _check_strings(name: str, value: Any, pos: dict) -> None:
    stack: list[tuple[Any, tuple]] = [(value, ())]
    while stack:
        item, path = stack.pop()
        if isinstance(item, str):
            problem = _text_problem(item)
            if problem:
                raise _invalid(name, pos.get(path, 0), f"string value: {problem}")
        elif isinstance(item, dict):
            for key, child in item.items():
                problem = _text_problem(key)
                if problem:
                    raise _invalid(name, pos.get(path + (key,), 0), f"key {key!r}: {problem}")
                stack.append((child, path + (key,)))
        elif isinstance(item, list):
            stack.extend((child, path + (i,)) for i, child in enumerate(item))


def load_json(name: str, text: Any) -> tuple[Any, dict]:
    if not isinstance(text, str):
        raise _invalid(name, 0, "file text must be a string")
    if len(text.encode("utf-8", "surrogatepass")) > MAX_TEXT_BYTES:
        raise DtcgError(TOO_LARGE, f"{name}: file is larger than {MAX_TEXT_BYTES} bytes", file=name)
    try:
        value = json.loads(text, parse_constant=_no_constant, parse_float=_finite)
    except json.JSONDecodeError as exc:
        raise _invalid(name, exc.lineno, f"invalid JSON: {exc.msg}") from None
    except ValueError as exc:
        raise _invalid(name, 0, f"invalid JSON: {exc}") from None
    except RecursionError:
        raise _invalid(name, 0, "nested too deeply") from None
    scan = _Scan(text)
    try:
        scan.value(())
    except RecursionError:
        raise _invalid(name, 0, "nested too deeply") from None
    if scan.dup:
        path, line = scan.dup
        raise _invalid(name, line, f"duplicate key {path[-1]!r}")
    _check_strings(name, value, scan.pos)
    return value, scan.pos


@dataclass
class Occurrence:
    path: str
    file: str
    scopes: list[tuple]
    line: int
    keys: list[str]
    type: str | None
    value: Any
    extra: dict[str, Any]
    aliases: list[tuple[str, int]]


@dataclass
class Token:
    path: str
    type: str
    occurrences: list[Occurrence]


@dataclass
class FileModel:
    name: str
    scopes: list[tuple]
    sha256: str
    skeleton: list


@dataclass
class Parsed:
    resolver_name: str
    resolver: dict
    resolver_sha256: str
    files: list[FileModel]
    tokens: dict[str, Token]
    warnings: list[str] = field(default_factory=list)


def context_key(scope: tuple) -> str:
    return f"{scope[1]}/{scope[2]}"


def _scope_json(scope: tuple) -> dict:
    if scope[0] == "set":
        return {"set": scope[1]}
    return {"modifier": scope[1], "context": scope[2]}


def _scope_tuple(raw: Any) -> tuple:
    if isinstance(raw, dict) and "set" in raw:
        return ("set", raw["set"])
    return ("modifier", raw["modifier"], raw["context"])


class _FileParse:
    def __init__(self, name: str, scopes: list[tuple], text: str):
        self.name = name
        self.scopes = scopes
        self.value, self.pos = load_json(name, text)
        self.sha256 = sha256(text)
        if not isinstance(self.value, dict):
            raise _invalid(name, 1, "a token file must be a JSON object")
        self.occs: list[Occurrence] = []
        self.skeleton = self.group(self.value, (), None)

    def line(self, path: tuple) -> int:
        while path:
            if path in self.pos:
                return self.pos[path]
            path = path[:-1]
        return 1

    def meta(self, key: str, value: Any, path: tuple, what: str) -> None:
        if key in _REFUSED_KEYS:
            raise _refuse(UNSUPPORTED_FEATURE, self.name, self.line(path), _REFUSED_KEYS[key],
                          "Remove it or write the tokens out in full.")
        if key == "$type" and not isinstance(value, str):
            raise _invalid(self.name, self.line(path), f"$type of {what} must be a string")
        expected = _KNOWN_META.get(key)
        if expected and not isinstance(value, expected):
            raise _invalid(self.name, self.line(path), f"{key} of {what} has the wrong type")

    def group(self, obj: dict, path: tuple, inherited: str | None) -> list:
        what = ".".join(path) or "the file root"
        for key in obj:
            if key.startswith("$"):
                self.meta(key, obj[key], path + (key,), what)
        current = obj["$type"] if "$type" in obj else inherited
        entries: list = []
        for key, child in obj.items():
            if key.startswith("$"):
                if key != "$extensions" and _holds_value(child):
                    raise _invalid(self.name, self.line(path + (key,)),
                                   f"{key!r} holds tokens, but names must not begin with $")
                hints = order_hints(child)
                entries.append(["m", key, child, hints] if hints else ["m", key, child])
                continue
            at = path + (key,)
            if not key or "." in key or "{" in key or "}" in key:
                raise _invalid(self.name, self.line(at),
                               f"name {key!r} must be non-empty and contain none of . {{ }}")
            if not isinstance(child, dict):
                raise _invalid(self.name, self.line(at), f"{'.'.join(at)} must be an object (a group or a token)")
            if "$value" in child:
                self.token(at, child, current)
                entries.append(["t", key])
            else:
                entries.append(["g", key, self.group(child, at, current)])
        return entries

    def token(self, path: tuple, obj: dict, inherited: str | None) -> None:
        dotted = ".".join(path)
        for key, value in obj.items():
            if not key.startswith("$"):
                raise _invalid(self.name, self.line(path + (key,)),
                               f"token {dotted} has a child {key!r}; tokens cannot contain tokens or groups")
            self.meta(key, value, path + (key,), f"token {dotted}")
        aliases: list[tuple[str, int]] = []
        self.scan(obj["$value"], path + ("$value",), aliases)
        occ = Occurrence(
            path=dotted, file=self.name, scopes=self.scopes, line=self.line(path),
            keys=list(obj), type=obj["$type"] if "$type" in obj else inherited,
            value=obj["$value"],
            extra={k: v for k, v in obj.items() if k not in ("$type", "$value")},
            aliases=aliases)
        self.occs.append(occ)

    def scan(self, value: Any, path: tuple, out: list) -> None:
        if isinstance(value, str):
            whole = _WHOLE_ALIAS.fullmatch(value)
            if whole:
                out.append((whole.group(1), self.line(path)))
            elif _ANY_ALIAS.search(value):
                raise _refuse(UNSUPPORTED_FEATURE, self.name, self.line(path),
                              f"partial reference in the string {value!r}",
                              "Use a value that is exactly one {token.path} alias.", spec_valid=False)
        elif isinstance(value, dict):
            if "$ref" in value:
                raise _refuse(UNSUPPORTED_FEATURE, self.name, self.line(path + ("$ref",)),
                              _REFUSED_KEYS["$ref"], "Use a {token.path} alias or write the value out.")
            for key, child in value.items():
                self.scan(child, path + (key,), out)
        elif isinstance(value, list):
            for i, child in enumerate(value):
                self.scan(child, path + (i,), out)


def _unescape(token: str) -> str:
    return token.replace("~1", "/").replace("~0", "~")


def _plain_name(line: int, resolver: str, kind: str, value: Any) -> None:
    if not isinstance(value, str) or not value or "/" in value or _text_problem(value):
        raise _refuse(UNSUPPORTED_RESOLVER, resolver, line, f"{kind} name {value!r}",
                      "Names must be non-empty text without '/'.")


def _text_field(name: str, spec: dict, key: str, line: int, what: str) -> None:
    if key in spec and not isinstance(spec[key], str):
        raise _invalid(name, line, f"{key} of {what} must be a string")


def _plan_resolver(name: str, resolver: Any, pos: dict) -> tuple[list[tuple[tuple, str, int]], list[str]]:
    def at(*path) -> int:
        path = tuple(path)
        while path:
            if path in pos:
                return pos[path]
            path = path[:-1]
        return 1

    if not isinstance(resolver, dict):
        raise _invalid(name, 1, "the resolver must be a JSON object")
    warnings: list[str] = []
    for key in resolver:
        if key not in _RESOLVER_KEYS:
            raise _refuse(UNSUPPORTED_RESOLVER, name, at(key), f"resolver key {key!r}",
                          "Resolver 2025.10 defines version, name, description, sets, modifiers, resolutionOrder, "
                          "$schema and $defs.", spec_valid=False)
    if "version" not in resolver:
        raise _invalid(name, 1, "the resolver needs a version")
    if resolver["version"] != FORMAT:
        raise _refuse(UNSUPPORTED_RESOLVER, name, at("version"), f"resolver version {resolver['version']!r}",
                      f"Only version {FORMAT} is supported.", spec_valid=False)
    for key in ("name", "description", "$schema"):
        _text_field(name, resolver, key, at(key), "the resolver")
    if "$defs" in resolver:
        warnings.append(f"{_where(name, at('$defs'))}: $defs is not used; it is kept as written and ignored for resolution")
    sets, modifiers = resolver.get("sets", {}), resolver.get("modifiers", {})
    if not isinstance(sets, dict) or not isinstance(modifiers, dict):
        raise _invalid(name, at("sets"), "sets and modifiers must be objects")
    for set_name, spec in sets.items():
        _plain_name(at("sets", set_name), name, "set", set_name)
        if not isinstance(spec, dict) or not isinstance(spec.get("sources"), list):
            raise _invalid(name, at("sets", set_name), f"set {set_name!r} needs a sources array")
        for key in spec:
            if key not in ("sources", "description", "$extensions"):
                raise _refuse(UNSUPPORTED_RESOLVER, name, at("sets", set_name, key),
                              f"key {key!r} on set {set_name!r}", "Sets take sources, description and $extensions.",
                              spec_valid=False)
        _text_field(name, spec, "description", at("sets", set_name, "description"), f"set {set_name!r}")
        if "$extensions" in spec and not isinstance(spec["$extensions"], dict):
            raise _invalid(name, at("sets", set_name, "$extensions"), f"$extensions of set {set_name!r} must be an object")
    for mod_name, spec in modifiers.items():
        _plain_name(at("modifiers", mod_name), name, "modifier", mod_name)
        if not isinstance(spec, dict) or not isinstance(spec.get("contexts"), dict):
            raise _invalid(name, at("modifiers", mod_name), f"modifier {mod_name!r} needs a contexts object")
        for key in spec:
            if key not in ("contexts", "default", "description", "$extensions"):
                raise _refuse(UNSUPPORTED_RESOLVER, name, at("modifiers", mod_name, key),
                              f"key {key!r} on modifier {mod_name!r}",
                              "Modifiers take contexts, default, description and $extensions.", spec_valid=False)
        _text_field(name, spec, "description", at("modifiers", mod_name, "description"), f"modifier {mod_name!r}")
        if "$extensions" in spec and not isinstance(spec["$extensions"], dict):
            raise _invalid(name, at("modifiers", mod_name, "$extensions"),
                           f"$extensions of modifier {mod_name!r} must be an object")
        if not spec["contexts"]:
            raise _invalid(name, at("modifiers", mod_name, "contexts"), f"modifier {mod_name!r} needs at least one context")
        if "default" in spec and not (isinstance(spec["default"], str) and spec["default"] in spec["contexts"]):
            raise _invalid(name, at("modifiers", mod_name, "default"),
                           f"default {spec['default']!r} is not a context of modifier {mod_name!r}")
        for ctx, sources in spec["contexts"].items():
            _plain_name(at("modifiers", mod_name, "contexts", ctx), name, "context", ctx)
            if not isinstance(sources, list):
                raise _invalid(name, at("modifiers", mod_name, "contexts", ctx),
                               f"context {ctx!r} of modifier {mod_name!r} must be an array of sources")
    if "resolutionOrder" not in resolver:
        raise _invalid(name, 1, "the resolver needs a resolutionOrder")
    order = resolver["resolutionOrder"]
    if not isinstance(order, list):
        raise _invalid(name, at("resolutionOrder"), "resolutionOrder must be an array")
    reached_sets: set[str] = set()
    reached_modifiers: set[str] = set()

    def source(item: Any, line: int, where: str) -> tuple[str, str]:
        if not isinstance(item, dict):
            raise _invalid(name, line, f"a source in {where} must be an object")
        if "$ref" not in item:
            raise _refuse(UNSUPPORTED_RESOLVER, name, line, f"inline source in {where}",
                          "Move the tokens into a file and reference it with {\"$ref\": \"file.json\"}.")
        ref = item["$ref"]
        if not isinstance(ref, str):
            raise _invalid(name, line, f"$ref in {where} must be a string")
        if len(item) > 1:
            raise _refuse(UNSUPPORTED_RESOLVER, name, line, f"$ref with keys beside it in {where} (shallow override)",
                          "Put the override in the referenced file or set.")
        if ref.startswith("#"):
            as_set = _SET_REF.fullmatch(ref)
            if as_set:
                target = _unescape(as_set.group(1))
                if target not in sets:
                    raise _invalid(name, line, f"{ref!r} in {where} names no set")
                return "set", target
            if _MODIFIER_REF.fullmatch(ref):
                raise _invalid(name, line, f"{ref!r} in {where}: a source cannot reference a modifier")
            if ref == "#/resolutionOrder" or ref.startswith("#/resolutionOrder/"):
                raise _invalid(name, line, f"{ref!r} in {where}: a source cannot point into resolutionOrder")
            raise _refuse(UNSUPPORTED_RESOLVER, name, line, f"pointer source {ref!r} in {where}",
                          "Only #/sets/<name> is supported as a same-document source.", spec_valid=False)
        if "#" in ref or "://" in ref or ref.startswith("//"):
            raise _refuse(UNSUPPORTED_RESOLVER, name, line, f"remote or partial file reference {ref!r} in {where}",
                          "Reference a whole token file by relative path.")
        if not safe_name(ref):
            raise _invalid(name, line, f"file reference {ref!r} in {where} must be a plain relative path")
        return "file", ref

    def expand(sources: list, path: tuple, stack: tuple, where: str) -> list[tuple[str, int]]:
        out: list[tuple[str, int]] = []
        for i, item in enumerate(sources):
            line = at(*path, i)
            kind, target = source(item, line, where)
            if kind == "file":
                out.append((target, line))
                continue
            if target in stack:
                raise _invalid(name, line, f"circular reference through set {target!r}")
            reached_sets.add(target)
            out.extend(expand(sets[target]["sources"], ("sets", target, "sources"), stack + (target,),
                              f"set {target!r}"))
        return out

    plan: list[tuple[tuple, str, int]] = []
    done: set[tuple] = set()
    inline_names: dict[str, int] = {}
    for i, item in enumerate(order):
        line = at("resolutionOrder", i)
        if not isinstance(item, dict):
            raise _invalid(name, line, "a resolutionOrder entry must be an object")
        if "$ref" in item:
            continue
        if not isinstance(item.get("name"), str) or not isinstance(item.get("type"), str):
            raise _invalid(name, line, "an inline resolutionOrder entry needs a name and a type")
        if item["type"] not in ("set", "modifier"):
            raise _invalid(name, line, f"an inline resolutionOrder entry has the type {item['type']!r}; "
                                       "it must be 'set' or 'modifier'")
        if item["name"] in inline_names:
            raise _invalid(name, line, f"the inline resolutionOrder name {item['name']!r} is used twice "
                                       f"(also at {_where(name, inline_names[item['name']])})")
        inline_names[item["name"]] = line
    for i, item in enumerate(order):
        line = at("resolutionOrder", i)
        if "$ref" not in item:
            raise _refuse(UNSUPPORTED_RESOLVER, name, line, "inline set or modifier in resolutionOrder",
                          "Define it under sets or modifiers and reference it.")
        if not isinstance(item["$ref"], str):
            raise _invalid(name, line, "$ref in resolutionOrder must be a string")
        if len(item) > 1:
            raise _refuse(UNSUPPORTED_RESOLVER, name, line, "$ref with keys beside it in resolutionOrder (shallow override)",
                          "Put the override in the referenced set or modifier.")
        match = _ORDER_REF.fullmatch(item["$ref"])
        target = _unescape(match.group(2)) if match else ""
        if not match or target not in (sets if match.group(1) == "sets" else modifiers):
            raise _invalid(name, line, f"resolutionOrder entry {item['$ref']!r} names no set or modifier")
        if match.group(1) == "sets":
            scope = ("set", target)
            if scope in done:
                continue
            done.add(scope)
            reached_sets.add(target)
            plan.extend((scope, ref, ref_line) for ref, ref_line in expand(
                sets[target]["sources"], ("sets", target, "sources"), (target,), f"set {target!r}"))
            continue
        reached_modifiers.add(target)
        for ctx, sources in modifiers[target]["contexts"].items():
            scope = ("modifier", target, ctx)
            if scope in done:
                continue
            done.add(scope)
            plan.extend((scope, ref, ref_line) for ref, ref_line in expand(
                sources, ("modifiers", target, "contexts", ctx), (), f"context {target}/{ctx}"))
    for set_name in sets:
        if set_name not in reached_sets:
            warnings.append(f"{_where(name, at('sets', set_name))}: set {set_name!r} is neither in resolutionOrder nor "
                            "referenced by a source or context; its files are ignored")
    for mod_name in modifiers:
        if mod_name not in reached_modifiers:
            warnings.append(f"{_where(name, at('modifiers', mod_name))}: modifier {mod_name!r} is not in "
                            "resolutionOrder; its files are ignored")
    return plan, warnings


def _merge(files: list[_FileParse]) -> dict[str, list[Occurrence]]:
    by_path: dict[str, list[Occurrence]] = {}
    for parsed in files:
        for occ in parsed.occs:
            by_path.setdefault(occ.path, []).append(occ)
    for path, occs in by_path.items():
        in_sets = [occ for occ in occs if any(scope[0] == "set" for scope in occ.scopes)]
        if len(in_sets) > 1:
            first, second = in_sets[0], in_sets[1]
            raise _refuse(UNSUPPORTED_RESOLVER, second.file, second.line,
                          f"token {path} defined twice in the resolver sets "
                          f"({_where(first.file, first.line)} and {_where(second.file, second.line)})",
                          "The spec lets the later source win; Vinc keeps one definition per set scope, "
                          "so define each token once.")
        owner: dict[tuple, Occurrence] = {}
        for occ in occs:
            for scope in occ.scopes:
                if scope[0] != "modifier":
                    continue
                first = owner.setdefault(scope, occ)
                if first is not occ:
                    raise _refuse(UNSUPPORTED_RESOLVER, occ.file, occ.line,
                                  f"token {path} defined twice in context {context_key(scope)} "
                                  f"({_where(first.file, first.line)} and {_where(occ.file, occ.line)})",
                                  "The spec lets the later source win; Vinc keeps one definition per context, "
                                  "so define each token once.")
        modifiers = {scope[1] for occ in occs for scope in occ.scopes if scope[0] == "modifier"}
        if len(modifiers) > 1:
            last = occs[-1]
            raise _refuse(UNSUPPORTED_RESOLVER, last.file, last.line,
                          f"non-orthogonal modifiers {', '.join(sorted(modifiers))} both define token {path}",
                          "Each token may be defined by at most one modifier.")
    paths = set(by_path)
    for path in by_path:
        parts = path.split(".")
        for i in range(1, len(parts)):
            if ".".join(parts[:i]) in paths:
                occ = by_path[path][0]
                raise _invalid(occ.file, occ.line, f"{path} sits inside the token {'.'.join(parts[:i])}")
    return by_path


def _alias_target(value: Any) -> str | None:
    if isinstance(value, str):
        whole = _WHOLE_ALIAS.fullmatch(value)
        return whole.group(1) if whole else None
    return None


def _alias_graph(by_path: dict[str, list[Occurrence]], profile: dict | None) -> dict[str, list[tuple[str, str, int]]]:
    graph: dict[str, list[tuple[str, str, int]]] = {}
    for path, occs in by_path.items():
        chosen = occs
        if profile is not None:
            pick = next((o for o in occs if any(s[0] == "modifier" and profile.get(s[1]) == s[2] for s in o.scopes)), None)
            if pick is None:
                pick = next((o for o in occs if any(s[0] == "set" for s in o.scopes)), None)
            chosen = [pick] if pick else []
        graph[path] = [(target, occ.file, line) for occ in chosen for target, line in occ.aliases if target in by_path]
    return graph


def _find_cycle(graph: dict[str, list[tuple[str, str, int]]]) -> tuple[list[str], tuple[str, int]] | None:
    state: dict[str, int] = {}
    for start in graph:
        if state.get(start):
            continue
        state[start] = 1
        stack = [iter(graph[start])]
        trail = [start]
        hops: list[tuple[str, int]] = []
        while stack:
            step = next(stack[-1], None)
            if step is None:
                state[trail.pop()] = 2
                stack.pop()
                if hops:
                    hops.pop()
                continue
            target, file, line = step
            if state.get(target) == 1:
                first = trail.index(target)
                return trail[first:] + [target], (hops + [(file, line)])[first]
            if not state.get(target):
                state[target] = 1
                stack.append(iter(graph[target]))
                trail.append(target)
                hops.append((file, line))
    return None


def _check_cycles(by_path: dict[str, list[Occurrence]]) -> None:
    found = _find_cycle(_alias_graph(by_path, None))
    if found is None:
        return
    contexts: dict[str, list[str]] = {}
    for occs in by_path.values():
        for occ in occs:
            for scope in occ.scopes:
                if scope[0] == "modifier" and scope[2] not in contexts.setdefault(scope[1], []):
                    contexts[scope[1]].append(scope[2])
    names = sorted(contexts)
    size = 1
    for modifier in names:
        size *= len(contexts[modifier]) + 1
    if size <= MAX_PROFILES:
        found = None
        for combo in itertools.product(*([None, *contexts[modifier]] for modifier in names)):
            found = _find_cycle(_alias_graph(by_path, dict(zip(names, combo))))
            if found:
                break
        if found is None:
            return
    else:
        found = _find_cycle(_alias_graph(by_path, dict.fromkeys(names)))
        if found is None:
            cycle, (file, line) = _find_cycle(_alias_graph(by_path, None))
            raise _refuse(UNSUPPORTED_RESOLVER, file, line,
                          f"too many context combinations ({size} > {MAX_PROFILES}) to prove there is no alias cycle "
                          f"(contexts added up show {' -> '.join(cycle)})",
                          "Vinc refuses it; split the modifiers or remove the alias that closes the ring.",
                          spec_valid=False)
    cycle, (file, line) = found
    raise _invalid(file, line, "alias cycle: " + " -> ".join(cycle))


def _resolve_types(by_path: dict[str, list[Occurrence]]) -> dict[str, str]:
    resolved: dict[str, str] = {}

    def resolve(path: str, chain: tuple) -> str:
        if path in resolved:
            return resolved[path]
        occs = by_path[path]
        declared = {occ.type for occ in occs if occ.type is not None}
        if len(declared) > 1:
            occ = occs[-1]
            raise _invalid(occ.file, occ.line, f"token {path} has the types {', '.join(sorted(declared))}")
        if declared:
            resolved[path] = next(iter(declared))
            return resolved[path]
        for occ in occs:
            target = _alias_target(occ.value)
            if target in by_path:
                if target in chain or target == path:
                    raise _invalid(occ.file, occ.line, f"alias cycle through {path} and {target}")
                resolved[path] = resolve(target, chain + (path,))
                return resolved[path]
        occ = occs[0]
        raise _invalid(occ.file, occ.line, f"token {path} has no $type, none to inherit and no alias to take it from")

    for path in by_path:
        resolve(path, ())
    return resolved


def _check_aliases(by_path: dict[str, list[Occurrence]], types: dict[str, str]) -> list[str]:
    warnings: list[str] = []
    for path, occs in by_path.items():
        for occ in occs:
            for target, line in occ.aliases:
                if target in by_path:
                    if _alias_target(occ.value) == target and types[target] != types[path]:
                        warnings.append(f"{_where(occ.file, line)}: {path} is {types[path]} but "
                                        f"{{{target}}} is {types[target]}")
                    continue
                parts = target.split(".")
                for i in range(len(parts) - 1, 0, -1):
                    if ".".join(parts[:i]) in by_path:
                        raise _invalid(occ.file, line,
                                       f"{{{target}}} points inside the token {'.'.join(parts[:i])}; "
                                       "curly braces name a whole token, never a property or an array item")
                warnings.append(f"{_where(occ.file, line)}: {path} aliases {{{target}}}, which no token file defines; "
                                "the value is stored and no edge is written")
    return warnings


def parse(files: Any, entry: str = "resolver.json") -> Parsed:
    texts: dict[str, str] = {}
    for item in files if isinstance(files, list) else []:
        name = item.get("name") if isinstance(item, dict) else None
        if not safe_name(name):
            raise _invalid(str(name), 0, "file names must be plain relative paths")
        if name in texts:
            raise _invalid(name, 0, "file given twice")
        texts[name] = item.get("text")
    if not safe_name(entry) or entry not in texts:
        raise _invalid(str(entry), 0, f"the resolver file {entry!r} is not among the files")
    total = sum(len(t.encode("utf-8", "surrogatepass")) for t in texts.values() if isinstance(t, str))
    if total > MAX_TEXT_BYTES:
        raise DtcgError(TOO_LARGE, f"the files together are larger than {MAX_TEXT_BYTES} bytes")
    resolver, pos = load_json(entry, texts[entry])
    plan, plan_warnings = _plan_resolver(entry, resolver, pos)
    order: list[str] = []
    scopes: dict[str, list[tuple]] = {}
    for scope, ref, line in plan:
        if ref == entry:
            raise _invalid(entry, line, "the resolver cannot reference itself")
        if ref not in texts:
            raise _invalid(entry, line, f"the file {ref!r} is not among the files")
        if ref not in scopes:
            order.append(ref)
            scopes[ref] = []
        if scope not in scopes[ref]:
            scopes[ref].append(scope)
    parsed_files = [_FileParse(ref, scopes[ref], texts[ref]) for ref in order]
    by_path = _merge(parsed_files)
    _check_cycles(by_path)
    types = _resolve_types(by_path)
    warnings = [*plan_warnings, *_check_aliases(by_path, types)]
    warnings.extend(f"{name}: not referenced by the resolver; ignored"
                    for name in texts if name != entry and name not in scopes)
    return Parsed(
        resolver_name=entry, resolver=resolver, resolver_sha256=sha256(texts[entry]),
        files=[FileModel(f.name, f.scopes, f.sha256, f.skeleton) for f in parsed_files],
        tokens={path: Token(path, types[path], occs) for path, occs in by_path.items()},
        warnings=warnings)


def default_prefix(topic: str) -> str:
    parts = [re.sub(r"[^a-z0-9]+", "-", seg.lower()).strip("-") for seg in str(topic).split("/")]
    return "-".join(p for p in parts if p) or "tokens"


def _slug(segment: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "-", segment.lower()).strip("-") or "x"


def token_ids(prefix: str, paths: list[str]) -> dict[str, str]:
    ids: dict[str, str] = {}
    lossy: list[tuple[str, str]] = []
    for path in paths:
        parts = path.split(".")
        slugs = [_slug(seg) for seg in parts]
        base = f"concept:{prefix}." + ".".join(slugs)
        if slugs == parts:
            ids[path] = base
        else:
            lossy.append((path, base))
    taken = set(ids.values())
    for path, base in lossy:
        digest = sha256(path)
        width = 6
        while f"{base}-{digest[:width]}" in taken:
            width += 2
        ids[path] = f"{base}-{digest[:width]}"
        taken.add(ids[path])
    return {path: ids[path] for path in paths}


def _token_props(token: Token) -> dict:
    dtcg: dict = {"path": token.path, "type": token.type, "files": []}
    order: dict = {}
    for i, occ in enumerate(token.occurrences):
        entry: dict = {"name": occ.file, "keys": occ.keys}
        if occ.extra:
            entry["extra"] = occ.extra
            for key, value in occ.extra.items():
                order.update(order_hints(value, f"/files/{i}/extra/{_esc(key)}"))
        dtcg["files"].append(entry)
        for scope in occ.scopes:
            if scope[0] == "set":
                dtcg["value"] = occ.value
                order.update(order_hints(occ.value, "/value"))
            else:
                dtcg.setdefault("contexts", {})[context_key(scope)] = occ.value
                order.update(order_hints(occ.value, "/contexts/" + _esc(context_key(scope))))
    first = token.occurrences[0]
    for key, field_name in (("$description", "description"), ("$extensions", "extensions"),
                            ("$deprecated", "deprecated")):
        if key in first.extra:
            dtcg[field_name] = first.extra[key]
    if order:
        dtcg["order"] = order
    return {"dtcg": dtcg, "code_ref": f"{first.file}#{token.path}"}


def _one_liner(token: Token) -> str:
    text = token.occurrences[0].extra.get("$description")
    return text.strip()[:MAX_ONE_LINER] if isinstance(text, str) else ""


def _fits(node_id: str, props: dict) -> None:
    if len(json.dumps(props, ensure_ascii=False)) > MAX_PROPS_CHARS:
        raise DtcgError(TOO_LARGE, f"{node_id}: the stored form would be larger than {MAX_PROPS_CHARS} characters")


def to_fragment(parsed: Parsed, topic: str, prefix: str | None = None) -> dict:
    prefix = prefix or default_prefix(topic)
    if not _PREFIX.fullmatch(prefix):
        raise _invalid(parsed.resolver_name, 0, f"prefix {prefix!r} must be lowercase letters, digits, '-', '_' or '.'")
    ids = token_ids(prefix, list(parsed.tokens))
    root_id = f"concept:{prefix}"
    root_dtcg = {
        "role": ROLE_SET, "format": FORMAT, "prefix": prefix, "tokens": len(parsed.tokens),
        "resolver": {"name": parsed.resolver_name, "sha256": parsed.resolver_sha256,
                     "value": parsed.resolver, "order": order_hints(parsed.resolver)},
        "files": [{"name": f.name, "sha256": f.sha256, "scopes": [_scope_json(scope) for scope in f.scopes],
                   "skeleton": f.skeleton}
                  for f in parsed.files],
    }
    root_props = {"dtcg": root_dtcg, "code_ref": parsed.resolver_name}
    _fits(root_id, root_props)
    nodes = [{"id": root_id, "type": "concept", "title": f"DTCG token set {prefix}", "domain": topic,
              "tags": ["design-token-set"], "props": root_props}]
    edges: list[dict] = []
    for path, token in parsed.tokens.items():
        props = _token_props(token)
        _fits(ids[path], props)
        node = {"id": ids[path], "type": "concept", "title": path, "domain": topic,
                "tags": ["design-token"], "props": props}
        liner = _one_liner(token)
        if liner:
            node["one_liner"] = liner
        nodes.append(node)
        evidence: dict[str, list[str]] = {}
        for occ in token.occurrences:
            for target, line in occ.aliases:
                if target in ids:
                    evidence.setdefault(target, []).append(f"{_where(occ.file, line)} {path} = {{{target}}}")
        for target, lines in evidence.items():
            edges.append({"from": ids[path], "to": ids[target], "type": "derives_from",
                          "evidence": "; ".join(dict.fromkeys(lines))})
    return {"nodes": nodes, "edges": edges, "warnings": list(parsed.warnings)}


def _build_group(entries: list, prefix: tuple, file: str, scope: tuple,
                 tokens: dict, missing: list, used: set) -> dict:
    out: dict = {}
    for entry in entries:
        tag, key = entry[0], entry[1]
        if tag == "m":
            out[key] = ordered(entry[2], entry[3] if len(entry) > 3 else None)
        elif tag == "g":
            out[key] = _build_group(entry[2], prefix + (key,), file, scope, tokens, missing, used)
        else:
            path = ".".join(prefix + (key,))
            built = _build_token(tokens.get(path), file, scope)
            if built is None:
                missing.append({"path": path, "file": file})
                continue
            used.add(path)
            out[key] = built
    return out


def _build_token(dtcg: dict | None, file: str, scope: tuple) -> dict | None:
    if dtcg is None:
        return None
    index = next((i for i, f in enumerate(dtcg["files"]) if f["name"] == file), None)
    if index is None:
        return None
    entry = dtcg["files"][index]
    order = dtcg.get("order") or {}
    out: dict = {}
    for key in entry["keys"]:
        if key == "$type":
            out[key] = dtcg["type"]
        elif key == "$value":
            if scope[0] == "set":
                out[key] = ordered(dtcg["value"], order, "/value")
            else:
                ckey = context_key(scope)
                out[key] = ordered(dtcg["contexts"][ckey], order, "/contexts/" + _esc(ckey))
        else:
            out[key] = ordered(entry["extra"][key], order, f"/files/{index}/extra/{_esc(key)}")
    return out


def render(value: Any) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n"


def from_nodes(rows: Any) -> dict:
    roots: list[tuple[str, dict]] = []
    found: list[tuple[str, dict]] = []
    for row in rows or []:
        props = row.get("props") if isinstance(row, dict) else None
        dtcg = props.get("dtcg") if isinstance(props, dict) else None
        if not isinstance(dtcg, dict):
            continue
        if dtcg.get("role") == ROLE_SET:
            roots.append((str(row.get("id")), dtcg))
        elif isinstance(dtcg.get("path"), str):
            found.append((str(row.get("id")), dtcg))
    if not roots:
        raise DtcgError(NO_SET, "no DTCG token set was found under this topic")
    if len(roots) > 1:
        raise DtcgError(AMBIGUOUS_SET, "this topic holds more than one token set: " + ", ".join(i for i, _ in roots))
    tokens: dict[str, dict] = {}
    owners: dict[str, str] = {}
    for node_id, dtcg in found:
        path = dtcg["path"]
        if path in tokens:
            raise DtcgError(INCONSISTENT_SET, f"two nodes carry the token path {path}: {owners[path]} and {node_id}")
        tokens[path] = dtcg
        owners[path] = node_id
    root_id, root = roots[0]
    try:
        return _export(root_id, root, tokens)
    except (KeyError, TypeError, AttributeError, IndexError, ValueError) as exc:
        raise DtcgError(INCONSISTENT_SET,
                        f"the stored token set {root_id} is malformed: {type(exc).__name__}: {exc}") from None


def _export(root_id: str, root: dict, tokens: dict) -> dict:
    resolver = root["resolver"]
    files = [{"name": resolver["name"], "text": render(ordered(resolver["value"], resolver.get("order")))}]
    sources = [{"name": resolver["name"], "sha256": resolver["sha256"]}]
    missing: list[dict] = []
    used: set[str] = set()
    for spec in root["files"]:
        scope = _scope_tuple(spec["scopes"][0])
        tree = _build_group(spec["skeleton"], (), spec["name"], scope, tokens, missing, used)
        files.append({"name": spec["name"], "text": render(tree)})
        sources.append({"name": spec["name"], "sha256": spec["sha256"]})
    return {"set": root_id, "files": files, "sources": sources, "tokens": len(used),
            "missing": missing, "stale": sorted(set(tokens) - used)}


def _is_token(value: Any) -> bool:
    return isinstance(value, dict) and "$value" in value


def _expand(value: Any, path: tuple) -> list[tuple[tuple, bool]]:
    if _is_token(value):
        return [(path, True)]
    if isinstance(value, dict) and value:
        out: list[tuple[tuple, bool]] = []
        for key, child in value.items():
            if key.startswith("$") or not isinstance(child, dict):
                out.append((path + (key,), False))
            else:
                out.extend(_expand(child, path + (key,)))
        return out
    return [(path, False)]


def _dotted(path: tuple) -> str:
    return ".".join(str(p) for p in path)


def _glimpse(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= 80 else text[:77] + "..."


def _walk(graph: Any, local: Any, path: tuple, file: str, out: list) -> None:
    if same(graph, local):
        return
    if isinstance(graph, dict) and isinstance(local, dict):
        if _is_token(graph) and _is_token(local):
            fields = [k for k in dict.fromkeys([*graph, *local])
                      if k not in graph or k not in local or not same(graph[k], local[k])]
            order_only = not fields
            out.append({"file": file, "path": _dotted(path), "token": True, "kind": "changed",
                        "detail": "key order differs" if order_only else "differs in " + ", ".join(fields)})
            return
        for key in graph:
            if key not in local:
                out.extend({"file": file, "path": _dotted(p), "token": tok, "kind": "missing_in_file"}
                           for p, tok in _expand(graph[key], path + (key,)))
        for key in local:
            if key not in graph:
                out.extend({"file": file, "path": _dotted(p), "token": tok, "kind": "missing_in_graph"}
                           for p, tok in _expand(local[key], path + (key,)))
        for key in graph:
            if key in local:
                _walk(graph[key], local[key], path + (key,), file, out)
        if set(graph) == set(local) and list(graph) != list(local):
            out.append({"file": file, "path": _dotted(path), "token": False, "kind": "order",
                        "detail": "keys are in a different order"})
        return
    out.append({"file": file, "path": _dotted(path), "token": False, "kind": "changed",
                "detail": f"graph {_glimpse(graph)} but file {_glimpse(local)}"})


def diff_files(expected: list[dict], actual: dict[str, Any]) -> list[dict]:
    out: list[dict] = []
    for item in expected:
        name = item["name"]
        text = actual.get(name)
        if text is None:
            out.append({"file": name, "path": "", "token": False, "kind": "file_missing"})
            continue
        try:
            local, _ = load_json(name, text)
        except DtcgError as exc:
            out.append({"file": name, "path": "", "token": False, "kind": "invalid_file", "detail": exc.note})
            continue
        graph, _ = load_json(name, item["text"])
        _walk(graph, local, (), name, out)
    return out
