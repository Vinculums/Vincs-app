from __future__ import annotations

from vinc_mcp import tools
from vinc_rag.exact import exact_terms


def _query_description(name: str) -> str:
    spec = next(s for s in tools.specs(hub=True) if s["name"] == name)
    return spec["inputSchema"]["properties"]["query"]["description"]


def test_both_search_tools_tell_the_model_to_quote_exact_text():
    for name in ("vinc_search", "search"):
        text = _query_description(name)
        assert "double quotes" in text and "exactly as written" in text, name


def test_a_query_sent_as_the_hint_asks_reaches_the_exact_arm():
    assert exact_terms("sign out does not work") == ()
    assert exact_terms('"sign out does not work"') == ("sign out does not work",)
    assert "PROJ-123" in exact_terms("what happened to PROJ-123")
    assert "#42" in exact_terms("is #42 merged")


def test_the_hint_examples_do_not_read_as_css_colours():
    import re
    for name in ("vinc_search", "search"):
        assert not re.search(r"#(?:[0-9A-Fa-f]{3,4}|[0-9A-Fa-f]{6}|[0-9A-Fa-f]{8})\b", _query_description(name)), name
