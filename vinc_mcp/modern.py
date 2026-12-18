# -*- coding: utf-8 -*-
from __future__ import annotations

import base64
import binascii
from typing import NamedTuple

from . import __version__

MODERN_VERSIONS = ("2026-07-28",)

META_VERSION = "io.modelcontextprotocol/protocolVersion"
META_CAPABILITIES = "io.modelcontextprotocol/clientCapabilities"
META_SERVER_INFO = "io.modelcontextprotocol/serverInfo"

HEADER_MISMATCH = -32020
MISSING_CLIENT_CAPABILITY = -32021
UNSUPPORTED_PROTOCOL_VERSION = -32022
INVALID_PARAMS = -32602

_NAME_FIELD = {"tools/call": "name", "prompts/get": "name", "resources/read": "uri",
               "tasks/get": "taskId", "tasks/update": "taskId", "tasks/cancel": "taskId"}

CACHE_HINTS = {
    "tools/list": (3_600_000, "public"),
    "prompts/list": (60_000, "private"),
    "events/list": (3_600_000, "public"),
    "skills/list": (60_000, "private"),
    "skills/get": (60_000, "private"),
    "resources/list": (60_000, "private"),
    "resources/read": (60_000, "private"),
}
DISCOVER_TTL_MS = 300_000

INPUT_REQUEST_METHODS = ("elicitation/create",)


class Rejection(NamedTuple):
    code: int
    message: str
    data: dict | None = None
    status: int = 400

    def reply(self, msg_id) -> dict:
        err: dict = {"code": self.code, "message": self.message}
        if self.data is not None:
            err["data"] = self.data
        return {"jsonrpc": "2.0", "id": msg_id, "error": err}


def supported_versions(handshake_versions) -> list[str]:
    return list(MODERN_VERSIONS) + [v for v in handshake_versions if v not in MODERN_VERSIONS]


def _meta_of(msg: dict) -> dict | None:
    params = msg.get("params")
    meta = params.get("_meta") if isinstance(params, dict) else None
    return meta if isinstance(meta, dict) else None


def requested_version(msg: dict):
    meta = _meta_of(msg)
    return None if meta is None else meta.get(META_VERSION)


def unsupported(requested: str, handshake_versions) -> Rejection:
    return Rejection(UNSUPPORTED_PROTOCOL_VERSION, "Unsupported protocol version",
                     {"supported": supported_versions(handshake_versions),
                      "requested": requested})


def classify(msg: dict, handshake_versions) -> tuple[str | None, Rejection | None]:
    if msg.get("method") == "initialize":
        return None, None
    want = requested_version(msg)
    if want is None or want in handshake_versions:
        return None, None
    if not isinstance(want, str) or not want:
        return None, Rejection(INVALID_PARAMS, f"_meta {META_VERSION} must be a version string")
    if want not in MODERN_VERSIONS:
        return None, unsupported(want, handshake_versions)
    if not isinstance(_meta_of(msg).get(META_CAPABILITIES), dict):
        return None, Rejection(INVALID_PARAMS,
                               f"missing required _meta field {META_CAPABILITIES}")
    return want, None


def server_info() -> dict:
    return {"name": "vinc", "version": __version__}


def complete(result: dict) -> dict:
    out = dict(result)
    out.setdefault("resultType", "complete")
    meta = dict(out["_meta"]) if isinstance(out.get("_meta"), dict) else {}
    meta.setdefault(META_SERVER_INFO, server_info())
    out["_meta"] = meta
    return out


def with_cache_hints(result: dict, method: str) -> dict:
    hint = CACHE_HINTS.get(method)
    if hint is None:
        return result
    return {**result, "ttlMs": hint[0], "cacheScope": hint[1]}


def decode_header_value(value: str) -> str:
    if value.startswith("=?base64?") and value.endswith("?=") and len(value) >= 11:
        try:
            return base64.b64decode(value[9:-2], validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError) as e:
            raise ValueError(f"bad base64 header value: {e}") from e
    return value


def encode_header_value(value: str) -> str:
    plain = (value == value.strip()
             and all(c == "\t" or 0x20 <= ord(c) <= 0x7E for c in value)
             and not (value.startswith("=?base64?") and value.endswith("?=")))
    if plain:
        return value
    return "=?base64?" + base64.b64encode(value.encode("utf-8")).decode("ascii") + "?="


def check_headers(headers, msg: dict, version: str | None) -> Rejection | None:
    header = headers.get("MCP-Protocol-Version")
    if version is None and header not in MODERN_VERSIONS:
        return None
    if header != version:
        return Rejection(HEADER_MISMATCH,
                         f"Header mismatch: MCP-Protocol-Version header {header!r} does not "
                         f"match body value {requested_version(msg)!r}")
    method = msg.get("method")
    got = headers.get("Mcp-Method")
    if got != method:
        return Rejection(HEADER_MISMATCH,
                         f"Header mismatch: Mcp-Method header {got!r} does not match body "
                         f"value {method!r}")
    field = _NAME_FIELD.get(str(method))
    if field is None:
        return None
    params = msg.get("params")
    body = params.get(field) if isinstance(params, dict) else None
    raw = headers.get("Mcp-Name")
    try:
        name = None if raw is None else decode_header_value(raw)
    except ValueError as e:
        return Rejection(HEADER_MISMATCH, f"Header mismatch: Mcp-Name: {e}")
    if name != body:
        return Rejection(HEADER_MISMATCH,
                         f"Header mismatch: Mcp-Name header {name!r} does not match body "
                         f"value {body!r}")
    return None


def request_headers(msg: dict) -> dict:
    version = requested_version(msg)
    if version not in MODERN_VERSIONS:
        return {}
    out = {"MCP-Protocol-Version": version, "Mcp-Method": str(msg.get("method") or "")}
    field = _NAME_FIELD.get(str(msg.get("method")))
    params = msg.get("params")
    name = params.get(field) if field and isinstance(params, dict) else None
    if isinstance(name, str):
        out["Mcp-Name"] = encode_header_value(name)
    return out


class MissingClientCapability(ValueError):
    def __init__(self, required: dict):
        super().__init__(f"client did not declare {sorted(required)}")
        self.required = required

    def rejection(self) -> Rejection:
        return Rejection(MISSING_CLIENT_CAPABILITY,
                         "Server requires a client capability this request did not declare",
                         {"requiredCapabilities": self.required})


def _require_elicitation(params: dict, caps: dict) -> None:
    mode = params.get("mode") or "form"
    declared = caps.get("elicitation")
    ok = isinstance(declared, dict) and (
        mode in declared or (mode == "form" and not declared))
    if not ok:
        raise MissingClientCapability({"elicitation": {mode: {}}})


def input_required(input_requests: dict | None = None, *, request_state: str | None = None,
                   client_capabilities: dict | None = None) -> dict:
    if not input_requests and not request_state:
        raise ValueError("input_required needs inputRequests or requestState")
    if request_state is not None and (not isinstance(request_state, str) or not request_state):
        raise ValueError("requestState must be a non-empty string")
    out: dict = {"resultType": "input_required"}
    if input_requests:
        if not isinstance(input_requests, dict):
            raise ValueError("inputRequests must be an object keyed by request id")
        caps = client_capabilities if isinstance(client_capabilities, dict) else {}
        reqs: dict = {}
        for key, req in input_requests.items():
            if not isinstance(key, str) or not key:
                raise ValueError("inputRequests keys must be non-empty strings")
            method = req.get("method") if isinstance(req, dict) else None
            if method not in INPUT_REQUEST_METHODS:
                raise ValueError(f"inputRequests[{key!r}]: unsupported method {method!r}")
            params = req.get("params")
            if not isinstance(params, dict):
                raise ValueError(f"inputRequests[{key!r}]: params must be an object")
            _require_elicitation(params, caps)
            reqs[key] = {"method": method, "params": params}
        out["inputRequests"] = reqs
    if request_state:
        out["requestState"] = request_state
    return out
