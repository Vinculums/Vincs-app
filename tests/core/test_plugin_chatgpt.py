from __future__ import annotations

import json
import re
import struct
import xml.etree.ElementTree as ET
from pathlib import Path

from vinc_mcp import events, roles, tools

PLUGIN = Path(__file__).resolve().parents[2] / "integrations" / "plugins" / "chatgpt"
_KEBAB = re.compile(r"^(?!.*(?:--|\.\.))[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?$")
_SEMVER = re.compile(r"\d+\.\d+\.\d+")
_HEX = re.compile(r"#[0-9A-Fa-f]{6}")
_FIELDS = {
    "$schema",
    "name",
    "version",
    "description",
    "author",
    "homepage",
    "repository",
    "license",
    "keywords",
    "extensions",
}
_INTERFACE = {
    "displayName",
    "shortDescription",
    "longDescription",
    "developerName",
    "category",
    "capabilities",
    "websiteURL",
    "supportURL",
    "privacyPolicyURL",
    "termsOfServiceURL",
    "defaultPrompt",
    "brandColor",
    "brandColorDark",
    "composerIcon",
    "composerIconDark",
    "logo",
    "logoDark",
    "screenshots",
}
_CATEGORIES = {
    "Productivity",
    "Creativity",
    "Developer Tools",
    "Business & Operations",
    "Data & Analytics",
    "Communication",
    "Education & Research",
    "Security",
    "Finance",
    "Healthcare",
    "Travel",
    "Entertainment",
    "Other",
}


def _manifest() -> dict:
    return json.loads((PLUGIN / "plugin.json").read_text(encoding="utf-8"))


def _frontmatter(text: str) -> dict:
    assert text.startswith("---\n"), "SKILL.md must open with front matter"
    out = {}
    for line in text[4:].split("\n---\n", 1)[0].splitlines():
        key, _, value = line.partition(": ")
        out[key] = value
    return out


def _rel_lum(color: str) -> float:
    r, g, b = (int(color[i:i + 2], 16) / 255.0 for i in (1, 3, 5))
    vals = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b)]
    return 0.2126 * vals[0] + 0.7152 * vals[1] + 0.0722 * vals[2]


def _contrast(a: str, b: str) -> float:
    hi, lo = sorted((_rel_lum(a), _rel_lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_manifest_fields_and_paths():
    manifest = _manifest()
    assert set(manifest) <= _FIELDS
    assert manifest["$schema"] == "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
    assert manifest["name"] == "vinc" and _KEBAB.fullmatch(manifest["name"])
    assert _SEMVER.fullmatch(manifest["version"])
    assert not (PLUGIN / ".codex-plugin").exists()
    assert not (PLUGIN / ".mcp.json").exists()
    assert (PLUGIN / "skills").is_dir()
    assert (PLUGIN / "mcp.json").is_file()

    openai = manifest["extensions"]["com.openai"]
    interface = openai["interface"]
    assert set(interface) <= _INTERFACE
    assert 1 <= len(interface["displayName"]) <= 30
    assert 1 <= len(interface["shortDescription"]) <= 30
    assert 1 <= len(interface["longDescription"]) <= 4000
    assert 1 <= len(interface["developerName"]) <= 80
    assert interface["category"] in _CATEGORIES
    for key in ("websiteURL", "supportURL", "privacyPolicyURL", "termsOfServiceURL"):
        assert interface[key].startswith("https://")
    prompts = interface["defaultPrompt"]
    assert 1 <= len(prompts) <= 3 and all(1 <= len(p) <= 128 and "@" not in p for p in prompts)
    assert len(set(prompts)) == len(prompts)
    assert _HEX.fullmatch(interface["brandColor"])
    assert _HEX.fullmatch(interface["brandColorDark"])
    assert _contrast(interface["brandColor"], "#FFFFFF") >= 2.0
    assert _contrast(interface["brandColorDark"], "#212121") >= 2.0

    for key in ("logo", "composerIcon", "composerIconDark"):
        rel = interface[key]
        assert rel.startswith("./") and ".." not in rel
        asset = PLUGIN / rel
        assert asset.is_file()
        if asset.suffix == ".png":
            raw = asset.read_bytes()
            assert raw[:8] == b"\x89PNG\r\n\x1a\n"
            width, height = struct.unpack(">II", raw[16:24])
            assert width == height and 48 <= width <= 4096
        elif asset.suffix == ".svg":
            root = ET.fromstring(asset.read_text(encoding="utf-8"))
            assert root.tag.endswith("svg")
            assert int(root.attrib["width"]) == int(root.attrib["height"]) >= 48

    review = openai["review"]
    assert not {"test_credentials", "reviewer_instructions"} & set(review)
    assert isinstance(review["commerce"], bool)
    positive = review["test_cases"]["positive"]
    negative = review["test_cases"]["negative"]
    assert len(positive) == 5 and len(negative) == 3
    hub_tools = {t["name"] for t in tools.specs(hub=True)}
    for case in positive:
        assert set(case) <= {"description", "prompt", "tools_triggered", "expected_behavior", "file_attachment_urls", "expected_output_url"}
        assert isinstance(case["description"], str) and 1 <= len(case["description"]) <= 4000
        assert isinstance(case["prompt"], str) and case["prompt"].strip()
        assert isinstance(case["tools_triggered"], str) and case["tools_triggered"].strip()
        for tool_name in [t.strip() for t in case["tools_triggered"].split(",")]:
            assert tool_name in hub_tools
        assert isinstance(case["expected_behavior"], str) and case["expected_behavior"].strip()
    for case in negative:
        assert set(case) <= {"description", "prompt"}
        assert isinstance(case["description"], str) and case["description"].strip()
        assert isinstance(case["prompt"], str) and case["prompt"].strip()
    assert isinstance(openai["publication"]["release_notes"], str) and openai["publication"]["release_notes"].strip()


def test_mcp_entry_is_the_hosted_server_with_oauth_dcr_and_no_secret():
    entry = json.loads((PLUGIN / "mcp.json").read_text(encoding="utf-8"))
    assert entry["$schema"] == "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json"
    server = entry["mcpServers"]["vinc"]
    assert server["type"] == "streamable-http" and server["url"] == roles.MCP_URL
    assert not {"headers", "bearer_token_env_var", "env"} & set(server)
    auth = server["extensions"]["com.openai"]["auth"]
    assert auth["type"] == "oauth"
    assert auth["client"] == {"mode": "dcr"}
    for key in ("authorizationUrl", "tokenUrl", "registrationUrl", "authorizationServerBase", "resource"):
        assert auth[key].startswith("https://")
    assert "offline_access" in auth["baseScopes"]


def test_skills_call_real_tools_and_name_real_events():
    names = {tool["name"] for tool in tools.TOOLS}
    found = sorted((PLUGIN / "skills").glob("*/SKILL.md"))
    assert [p.parent.name for p in found] == ["vinc-events", "vinc-roles"]
    for path in found:
        text = path.read_text(encoding="utf-8")
        meta = _frontmatter(text)
        assert meta["name"] == path.parent.name and not meta["name"].startswith("agent-")
        assert 40 < len(meta["description"]) <= 1024
        for called in set(re.findall(r"`(vinc_[a-z_]+)`", text)):
            assert called in names, f"{path.parent.name} names an unknown tool {called}"
    watched = (PLUGIN / "skills" / "vinc-events" / "SKILL.md").read_text(encoding="utf-8")
    listed = set(re.findall(r"`([a-z]+\.[a-z_]+)`", watched)) - {"data.run"}
    assert listed == set(events.KINDS)
