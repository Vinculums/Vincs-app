from __future__ import annotations

import io
import json
import re
import shutil
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace

import pytest

from api import cli, remote_client, vault_import
from store.vault.notes import LinkIndex, link_strings, read_front

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "markdown_notes"

MAYA, HYBRID, KG, JISIK = ("People/Maya Chen.md", "Research/Concepts/Hybrid Search.md",
                           "Research/Concepts/Knowledge Graph.md", "Research/Concepts/지식 그래프.md")
USE, KEYWORD, DASH = "Decisions/Use hybrid search.md", "Decisions/Keyword only search.md", "Dashboard.md"
NOTES = {MAYA, HYBRID, KG, JISIK, USE, KEYWORD, DASH}
PAIRS = {
    (MAYA, HYBRID): {"body"}, (MAYA, KG): {"body"},
    (HYBRID, MAYA): {"body"}, (HYBRID, KG): {"body"},
    (KG, JISIK): {"body"}, (KG, HYBRID): {"body"}, (JISIK, KG): {"body"},
    (USE, MAYA): {"decided_by", "attendees"}, (USE, KG): {"attendees"},
    (USE, KEYWORD): {"supersedes"}, (USE, HYBRID): {"body"},
    (DASH, MAYA): {"owner"}, (DASH, USE): {"body"},
}


def _vault(tmp_path: Path) -> Path:
    dst = tmp_path / "vault"
    shutil.copytree(FIXTURE, dst)
    return dst


def _run(argv: list[str]) -> tuple[int, dict]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(["--json", *argv])
    text = out.getvalue() or err.getvalue()
    return code, json.loads(text[text.index("{"):])


def _read(data: str):
    from api.cli_tools import _bridge
    from vinc_mcp import tools
    with _bridge(SimpleNamespace(cmd="doc", data=data)) as bridge:
        docs = tools.call("vinc_doc_list", {"detail": "full", "limit": 200}, bridge)["docs"]
        mine = {d["origin"].split(":", 1)[1]: d for d in docs
                if str(d.get("origin") or "").startswith("markdown:")}
        texts = {rel: tools.call("vinc_doc_get", {"doc_id": d["doc_id"]}, bridge)["text"]
                 for rel, d in mine.items()}
        mirrors, edges = {}, set()
        for rel, d in mine.items():
            mid = "concept:doc." + d["doc_id"]
            mirrors[rel] = tools.call("vinc_node", {"node_id": mid}, bridge)["node"]
            for e in tools.call("vinc_edges", {"node": mid}, bridge)["edges"]:
                edges.add((e["from"], e["to"], e["type"], e.get("evidence")))
    return mine, texts, mirrors, edges


def test_the_vault_reads_into_notes_links_and_a_report():
    vault = vault_import.read_vault(FIXTURE)
    notes = {n.rel: n for n in vault.notes}
    assert set(notes) == NOTES
    assert vault.skipped == [{"path": "Empty.md", "reason": "empty note"}]
    assert vault.pairs == PAIRS
    assert vault.dangling == {"Jordan Lee": [KEYWORD], "Vector Database": [HYBRID]}
    assert vault.embeds == [{"from": HYBRID, "target": "Hybrid diagram.png", "found": False}]
    assert [n.rel for n in vault.notes if n.dataview] == [DASH]
    assert notes[HYBRID].tags == ["concept", "rag", "retrieval/dense"]
    assert notes[MAYA].tags == ["people/advisor", "lab"]
    assert notes[JISIK].tags == ["한국어", "그래프/기초"]
    assert notes[KG].tags == ["concept"]
    assert notes[MAYA].props == {"type": "person", "role": "Professor"}
    assert notes[USE].props == {"type": "decision", "status": "accepted", "date": "2026-10-21",
                                "decided_by": "[[Maya Chen]]", "supersedes": "[[Keyword only search]]"}
    assert (notes[KG].topic, notes[MAYA].topic, notes[HYBRID].topic, notes[DASH].topic) == (
        "research/graphs", "People", "Research/Concepts", None)
    assert notes[MAYA].text == (FIXTURE / MAYA).read_text(encoding="utf-8")


def test_front_matter_forms_note_apps_write():
    front, body, problem = read_front(
        "---\ntags: a, b\nstatus: done # later\naliases:\n  - \"One\"\n  - 'Two'\nup: [\"[[X]]\", \"[[Y|y]]\"]\n"
        "note: |\n  line one\n  line two\nnested:\n  k: v\nbare: [[Z]]\n---\nbody\n")
    assert front == {"tags": "a, b", "status": "done", "aliases": ["One", "Two"], "up": ["[[X]]", "[[Y|y]]"],
                     "note": "line one\nline two\n", "nested": {"k": "v"}, "bare": [["Z"]]}
    assert body == "body\n" and problem is None
    assert link_strings(front["bare"]) == ["[[Z]]"]
    assert read_front("---\nno end\n") == ({}, "---\nno end\n", None)
    front, body, problem = read_front("---\nk: \"open\n---\nbody\n")
    assert front == {} and body == "body\n" and "unterminated" in problem


def test_import_stores_every_note_and_link_and_a_rerun_rewrites_nothing(tmp_path, monkeypatch):
    data = str(tmp_path / "db")
    monkeypatch.setenv("MEMORY_DATA_DIR", data)
    root = _vault(tmp_path)
    code, report = _run(["--target", "local", "import", "markdown", str(root)])
    assert code == 0, report
    assert report["notes"]["written"] == 7 and report["notes"]["documents"] == 7
    assert report["notes"]["skipped"] == [{"path": "Empty.md", "reason": "empty note"}]
    assert [d["target"] for d in report["links"]["dangling"]] == ["Jordan Lee", "Vector Database"]
    assert report["links"]["embeds"][0]["target"] == "Hybrid diagram.png"
    assert report["links"]["dataview_blocks"] == [{"path": DASH, "blocks": 1}]
    assert report["edges"]["ingests"] == 1

    docs, texts, mirrors, edges = _read(data)
    assert set(docs) == NOTES
    for rel in NOTES:
        assert texts[rel] == (root / rel).read_text(encoding="utf-8")
        assert docs[rel]["title"] == Path(rel).stem
    assert mirrors[HYBRID]["tags"] == ["concept", "rag", "retrieval/dense"]
    assert mirrors[JISIK]["tags"] == ["한국어", "그래프/기초"]
    assert mirrors[MAYA]["props"] == {"type": "person", "role": "Professor"}
    assert mirrors[USE]["props"]["type"] == "decision"
    assert mirrors[KG]["domain"] == "research/graphs"
    assert mirrors[MAYA]["domain"] == "People"

    mid = {rel: "concept:doc." + d["doc_id"] for rel, d in docs.items()}
    semantic = {(a, b, t): ev for a, b, t, ev in edges if t in ("RELATED_TO", "SUPERSEDES")}
    for (src, dst), wheres in PAIRS.items():
        a, b = mid[src], mid[dst]
        assert any({x, y} == {a, b} for x, y, _t in semantic), (src, dst)
    assert semantic[(mid[USE], mid[KEYWORD], "SUPERSEDES")] == "supersedes"
    assert semantic[(mid[USE], mid[MAYA], "RELATED_TO")] == "attendees, decided_by"
    assert semantic[(mid[DASH], mid[MAYA], "RELATED_TO")] == "owner"

    revs = {rel: (m["rev"], m["updated_at"]) for rel, m in mirrors.items()}
    stamps = {rel: d["updated_at"] for rel, d in docs.items()}
    code, again = _run(["--target", "local", "import", "markdown", str(root)])
    assert code == 0, again
    assert again["notes"]["written"] == 0 and again["notes"]["unchanged"] == 7
    assert again["calls"]["made"] == 2
    docs2, _texts, mirrors2, edges2 = _read(data)
    assert {rel: d["updated_at"] for rel, d in docs2.items()} == stamps
    assert {rel: (m["rev"], m["updated_at"]) for rel, m in mirrors2.items()} == revs
    assert edges2 == edges

    (root / KG).write_text((root / KG).read_text(encoding="utf-8") + "\nAlso see [[Dashboard]].\n",
                           encoding="utf-8")
    code, edited = _run(["--target", "local", "import", "markdown", str(root)])
    assert code == 0, edited
    assert edited["notes"]["written"] == 1 and edited["notes"]["unchanged"] == 6
    docs3, _texts, _mirrors, edges3 = _read(data)
    assert docs3[KG]["doc_id"] == docs[KG]["doc_id"]
    assert (mid[KG], mid[DASH], "RELATED_TO", "body") in edges3


def test_dry_run_writes_nothing_and_counts(tmp_path, monkeypatch):
    data = str(tmp_path / "db")
    monkeypatch.setenv("MEMORY_DATA_DIR", data)
    code, report = _run(["--target", "local", "import", "markdown", str(FIXTURE), "--dry-run"])
    assert code == 0, report
    assert report["dry_run"] is True and report["applied"] is False
    assert report["notes"]["would_write"] == 7 and report["notes"]["written"] == 0
    assert report["edges"]["planned"] == 10 and report["edges"]["sent"] == 0
    assert _read(data)[0] == {}


def test_notes_that_cannot_be_read_are_skipped_with_the_reason(tmp_path):
    root = _vault(tmp_path)
    (root / "Broken.md").write_bytes(b"\xff\xfe not utf-8 \x80")
    vault = vault_import.read_vault(root)
    assert {"path": "Broken.md", "reason": "not UTF-8 text"} in vault.skipped
    assert len(vault.notes) == 7


def test_import_without_a_pack_or_a_vault_is_a_usage_error(capsys):
    assert cli.main(["--target", "local", "import"]) == 2
    assert "import markdown" in capsys.readouterr().err


class _Hub:
    def __init__(self, remaining=None, fail_at=None, topic_limit=False, rate_limit_once=False):
        self.remaining, self.fail_at, self.topic_limit = remaining, fail_at, topic_limit
        self.rate_limit_once = rate_limit_once
        self.calls, self.spaces, self.puts = [], set(), 0

    def __call__(self, tool, args, *, space="personal", **_kw):
        self.calls.append((tool, dict(args)))
        self.spaces.add(space)
        if self.rate_limit_once and tool == "vinc_doc_put":
            self.rate_limit_once = False
            raise remote_client.RemoteFailure({"error": {"code": "rate_limited", "message": "slow down",
                                                         "details": {"retry_after_s": 2}}}, 6)
        if self.remaining is not None:
            if self.remaining <= 0:
                raise remote_client.RemoteFailure({"error": {"code": "quota_exceeded",
                                                             "message": "daily quota reached"}}, 6)
            self.remaining -= 1
        if tool == "vinc_whoami":
            quota = ({"metered": True, "limit": 300, "remaining": self.remaining,
                      "resets_at": "2026-11-22T00:00:00Z"} if self.remaining is not None
                     else {"metered": False})
            return {"owner": "team:t", "spaces": [{"id": "team-x", "quota": quota}]}
        if tool == "vinc_doc_list":
            return {"docs": [], "has_more": False}
        if tool == "vinc_doc_put":
            if self.topic_limit and "topic" in args:
                raise remote_client.RemoteFailure({"error": {"code": "domain_limit_reached",
                                                             "message": "topic limit"}}, 1)
            self.puts += 1
            if self.fail_at is not None and self.puts == self.fail_at:
                self.remaining = 0
            return {"doc_id": "d" + str(abs(hash(args["origin"])))[:12], "created": True, "skipped": False}
        if tool == "vinc_ingest":
            return {"executed": True, "merged": {"edges": {"created": len(args["edges"])}}}
        raise AssertionError(tool)


def _account(monkeypatch, hub, *extra):
    monkeypatch.setattr(remote_client, "call", hub)
    monkeypatch.setattr(vault_import.time, "sleep", lambda s: hub.calls.append(("sleep", s)))
    return _run(["--target", "account", "import", "markdown", str(FIXTURE), "--space", "team-x", *extra])


def _tools(hub):
    return [c[0] for c in hub.calls]


def test_a_hosted_space_gets_the_same_import_in_batched_calls(monkeypatch):
    hub = _Hub(remaining=100)
    code, report = _account(monkeypatch, hub)
    assert code == 0, report
    assert hub.spaces == {"team-x"}
    assert _tools(hub) == ["vinc_whoami", "vinc_doc_list"] + ["vinc_doc_put"] * 7 + ["vinc_ingest"]
    assert report["calls"] == {"planned": 10, "made": 10}
    ingest = hub.calls[-1][1]
    assert len(ingest["nodes"]) == 7 and len(ingest["edges"]) == 10
    assert report["quota"]["remaining"] == 99


def test_a_hosted_import_that_would_pass_the_quota_sends_what_fits_and_says_so(monkeypatch):
    hub = _Hub(remaining=6)
    code, report = _account(monkeypatch, hub)
    assert code == 6
    assert _tools(hub).count("vinc_doc_put") == 3
    assert _tools(hub)[-1] == "vinc_ingest"
    assert report["notes"]["not_sent"] == 4
    assert report["stopped"]["reason"] == "quota_exceeded"
    assert "2026-11-22T00:00:00Z" in report["stopped"]["message"]
    assert "Run the same command again" in report["stopped"]["message"]
    sent = {e["from"] for e in hub.calls[-1][1]["edges"]} | {e["to"] for e in hub.calls[-1][1]["edges"]}
    assert sent <= {n["id"] for n in hub.calls[-1][1]["nodes"]}


def test_a_hosted_import_with_no_room_writes_nothing(monkeypatch):
    hub = _Hub(remaining=2)
    code, report = _account(monkeypatch, hub)
    assert code == 6
    assert "vinc_doc_put" not in _tools(hub) and "vinc_ingest" not in _tools(hub)
    assert report["notes"]["not_sent"] == 7


def test_a_hosted_import_stops_cleanly_when_the_quota_runs_out_midway(monkeypatch):
    hub = _Hub(remaining=None, fail_at=2)
    code, report = _account(monkeypatch, hub)
    assert code == 6
    assert _tools(hub).count("vinc_doc_put") == 3
    assert report["stopped"]["reason"] == "quota_exceeded"
    assert report["notes"]["not_sent"] == 5 and report["notes"]["documents"] == 2
    assert "vinc_ingest" not in _tools(hub)
    assert report["stopped"]["message"] == "daily quota reached"


def test_a_rate_limited_call_waits_and_retries(monkeypatch):
    hub = _Hub(remaining=None, rate_limit_once=True)
    code, report = _account(monkeypatch, hub)
    assert code == 0, report
    assert ("sleep", 2.0) in hub.calls
    assert report["notes"]["written"] == 7


def test_a_topic_limit_keeps_the_note_without_its_topic(monkeypatch):
    hub = _Hub(remaining=None, topic_limit=True)
    code, report = _account(monkeypatch, hub)
    assert code == 0, report
    assert report["notes"]["written"] == 7
    assert len(report["notes"]["topic_dropped"]) == 6


def test_a_hosted_dry_run_reads_but_never_writes(monkeypatch):
    hub = _Hub(remaining=50)
    code, report = _account(monkeypatch, hub, "--dry-run")
    assert code == 0, report
    assert _tools(hub) == ["vinc_whoami", "vinc_doc_list"]
    assert report["notes"]["would_write"] == 7 and report["calls"]["planned"] == 10


def test_space_needs_the_account_target(capsys):
    assert cli.main(["--target", "local", "import", "markdown", str(FIXTURE), "--space", "team-x"]) == 2
    assert "--space requires --target account" in capsys.readouterr().err


@pytest.mark.parametrize("target", ["Maya", "maya chen", "People/Maya Chen", "Maya Chen.md"])
def test_a_link_resolves_by_filename_path_or_alias(target):
    vault = vault_import.read_vault(FIXTURE)
    index = LinkIndex((n.rel, n.aliases) for n in vault.notes)
    assert index.resolve(target, DASH) == MAYA


def test_a_hosted_import_without_a_key_says_so_and_writes_nothing(monkeypatch):
    def refuse(tool, args, **_kw):
        raise remote_client.RemoteFailure({"error": {"code": "not_authenticated",
                                                     "message": "Set VINC_API_KEY"}}, 4)
    monkeypatch.setattr(remote_client, "call", refuse)
    code, report = _run(["--target", "account", "import", "markdown", str(FIXTURE)])
    assert code == 4
    assert report["stopped"] == {"reason": "not_authenticated", "message": "Set VINC_API_KEY"}


def test_a_stopped_import_still_prints_its_counts_for_a_person(monkeypatch, capsys):
    hub = _Hub(remaining=6)
    monkeypatch.setattr(remote_client, "call", hub)
    code = cli.main(["--format", "human", "--target", "account", "import", "markdown", str(FIXTURE),
                     "--space", "team-x"])
    assert code == 6
    out = capsys.readouterr().out
    assert "notes: 8 found, 3 written" in out
    assert "stopped: This import needs" in out


def _unknown(op="11111111-2222-3333-4444-555555555555"):
    command = f"vinc operation status {op} --target account --space team-x"
    return remote_client.RemoteFailure({"error": {
        "code": "outcome_unknown",
        "message": f"No answer within 30 s; the write may have applied. Operation id: {op}. "
                   f"Check it with `{command}` before retrying.",
        "details": {"operation_id": op, "next": command}}}, 7)


def test_a_note_write_with_an_unknown_outcome_stops_the_run_and_names_the_operation(monkeypatch):
    hub = _Hub(remaining=None)

    def flaky(tool, args, **kw):
        if tool == "vinc_doc_put":
            hub.calls.append((tool, dict(args)))
            raise _unknown()
        return hub(tool, args, **kw)
    monkeypatch.setattr(remote_client, "call", flaky)
    code, report = _run(["--target", "account", "import", "markdown", str(FIXTURE), "--space", "team-x"])
    assert code == 7
    assert _tools(hub).count("vinc_doc_put") == 1 and "vinc_ingest" not in _tools(hub)
    stopped = report["stopped"]
    assert stopped["reason"] == "outcome_unknown"
    assert stopped["path"] == report["notes"]["failed"][0]["path"]
    assert stopped["operation_id"] == "11111111-2222-3333-4444-555555555555"
    assert "vinc operation status 11111111-2222-3333-4444-555555555555" in stopped["next"]
    assert stopped["path"] in stopped["message"] and "vinc operation status" in stopped["message"]
    assert report["notes"]["not_sent"] == 6


def test_an_ingest_with_an_unknown_outcome_stops_and_names_the_operation(monkeypatch):
    hub = _Hub(remaining=None)

    def flaky(tool, args, **kw):
        if tool == "vinc_ingest":
            raise _unknown("99999999-2222-3333-4444-555555555555")
        return hub(tool, args, **kw)
    monkeypatch.setattr(remote_client, "call", flaky)
    code, report = _run(["--target", "account", "import", "markdown", str(FIXTURE), "--space", "team-x"])
    assert code == 7
    assert report["stopped"]["reason"] == "outcome_unknown"
    assert report["stopped"]["operation_id"] == "99999999-2222-3333-4444-555555555555"
    assert "vinc operation status" in report["stopped"]["next"]


def test_a_rate_limit_that_does_not_lift_stops_within_the_total_wait_cap(monkeypatch):
    waits = []

    def slow(tool, args, **kw):
        if tool == "vinc_whoami":
            return {"quota": {"metered": False}}
        if tool == "vinc_doc_list":
            return {"docs": [], "has_more": False}
        raise remote_client.RemoteFailure({"error": {"code": "rate_limited", "message": "slow",
                                                     "details": {"retry_after_s": 60}}}, 6)
    monkeypatch.setattr(remote_client, "call", slow)
    monkeypatch.setattr(vault_import.time, "sleep", waits.append)
    code, report = _run(["--target", "account", "import", "markdown", str(FIXTURE)])
    assert code == 6
    assert sum(waits) <= vault_import.RATE_WAIT_TOTAL_S
    assert report["stopped"]["reason"] == "rate_limited"
    assert "Run the same command again" in report["stopped"]["message"]
    assert report["notes"]["failed"] == []


def test_a_link_out_of_the_vault_is_never_followed(tmp_path):
    root = _vault(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.md").write_text("SECRET\n", encoding="utf-8")
    (root / "Linked.md").symlink_to(outside / "secret.md")
    (root / "LinkedDir").symlink_to(outside, target_is_directory=True)
    (root / "Loop").symlink_to(root, target_is_directory=True)
    (root / "Alias of Maya.md").symlink_to(root / MAYA)
    vault = vault_import.read_vault(root)
    rels = {n.rel for n in vault.notes}
    assert "Linked.md" not in rels and not any(r.startswith(("LinkedDir/", "Loop/")) for r in rels)
    assert {"path": "Linked.md", "reason": "outside the folder"} in vault.skipped
    assert {"path": "LinkedDir", "reason": "outside the folder"} in vault.skipped
    assert "Alias of Maya.md" in rels
    assert all("SECRET" not in n.text for n in vault.notes)


def test_the_dry_run_and_the_report_warn_that_mirror_fields_are_replaced(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MEMORY_DATA_DIR", str(tmp_path / "db"))
    assert cli.main(["--format", "human", "--target", "local", "import", "markdown", str(FIXTURE),
                     "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert vault_import.MIRROR_WARNING not in out
    assert vault_import.MIRROR_WARNING.startswith("each run replaces the tags and properties")
    root = _vault(tmp_path)
    assert _run(["--target", "local", "import", "markdown", str(root)])[0] == 0
    (root / "People" / "Maya Chen.md").write_text("---\ntags: [changed]\n---\nnew text\n", encoding="utf-8")
    code, report = _run(["--target", "local", "import", "markdown", str(root), "--dry-run"])
    assert report["warning"] == vault_import.MIRROR_WARNING
    assert "People/Maya Chen.md" in report["notes"]["mirrors_replaced"]
    assert cli.main(["--format", "human", "--target", "local", "import", "markdown", str(root),
                     "--dry-run"]) == 0
    assert vault_import.MIRROR_WARNING in capsys.readouterr().out


def test_a_rerun_counts_its_edges_as_unchanged_not_created(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_DATA_DIR", str(tmp_path / "db"))
    code, first = _run(["--target", "local", "import", "markdown", str(FIXTURE)])
    assert code == 0, first
    assert first["edges"]["created"] == 10 and first["edges"]["unchanged"] == 0
    code, again = _run(["--target", "local", "import", "markdown", str(FIXTURE)])
    assert code == 0, again
    assert again["edges"]["created"] == 0 and again["edges"]["unchanged"] == 10
    assert again["edges"]["skipped_duplicate"] == 0


def test_a_resent_edge_with_the_same_values_is_counted_unchanged(tmp_path):
    from api import fragment
    from store.config import load_config
    from api.server import VincApp
    app = VincApp.open(load_config({"data_dir": str(tmp_path / "db")}), quiet_boot=True)
    try:
        frag = {"owner": "tenant:local",
                "nodes": [{"id": "concept:a-node", "type": "concept", "title": "A"},
                          {"id": "concept:b-node", "type": "concept", "title": "B"}],
                "edges": [{"from": "concept:a-node", "to": "concept:b-node", "type": "relates_to",
                           "evidence": "body"}]}
        first = fragment.merge_fragment(frag, store=app.store)["merged"]["edges"]
        again = fragment.merge_fragment(frag, store=app.store)["merged"]["edges"]
        changed = fragment.merge_fragment(
            {**frag, "edges": [{**frag["edges"][0], "evidence": "other"}]},
            store=app.store)["merged"]["edges"]
    finally:
        app.close()
    assert first == {"created": 1}
    assert again == {"created": 1, "unchanged": 1}
    assert changed == {"created": 1}


def test_a_pair_linked_both_ways_with_different_evidence_is_one_stable_edge(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_DATA_DIR", str(tmp_path / "db"))
    root = _vault(tmp_path)
    (root / MAYA).write_text((root / MAYA).read_text(encoding="utf-8") + "Decided [[Use hybrid search]].\n",
                             encoding="utf-8")
    code, first = _run(["--target", "local", "import", "markdown", str(root)])
    assert code == 0, first
    docs, _texts, mirrors, edges = _read(str(tmp_path / "db"))
    mid = {rel: "concept:doc." + d["doc_id"] for rel, d in docs.items()}
    between = [e for e in edges if {e[0], e[1]} == {mid[MAYA], mid[USE]} and e[2] == "RELATED_TO"]
    assert len(between) == 1
    assert set(between[0][3].split(", ")) == {"attendees", "body", "decided_by"}
    revs = {rel: m["rev"] for rel, m in mirrors.items()}
    code, again = _run(["--target", "local", "import", "markdown", str(root)])
    assert code == 0, again
    assert again["edges"]["created"] == 0
    _docs, _texts, mirrors2, edges2 = _read(str(tmp_path / "db"))
    assert {rel: m["rev"] for rel, m in mirrors2.items()} == revs
    assert edges2 == edges


def test_the_command_is_import_markdown_and_new_notes_carry_the_markdown_origin(tmp_path, monkeypatch):
    data = str(tmp_path / "db")
    monkeypatch.setenv("MEMORY_DATA_DIR", data)
    code, report = _run(["--target", "local", "import", "markdown", str(FIXTURE)])
    assert code == 0, report
    assert report["kind"] == "import.markdown" and report["folder"] == str(FIXTURE.resolve())
    assert report["notes"]["written"] == 7
    docs = _read(data)[0]
    assert {d["origin"] for d in docs.values()} == {"markdown:" + rel for rel in NOTES}


OLD_NAME = "obsid" "ian"


def test_the_old_subcommand_name_is_an_unknown_choice_and_no_help_lists_it(capsys):
    try:
        code = cli.main(["--target", "local", "import", OLD_NAME, str(FIXTURE), "--dry-run"])
    except SystemExit as exc:
        code = exc.code
    assert code == 2
    err = capsys.readouterr().err
    assert "invalid choice" in err, err
    assert OLD_NAME not in err.lower().split("choose from", 1)[1], err
    for argv in (["import", "--help"], ["--help"]):
        try:
            assert cli.main(argv) == 0
        except SystemExit as exc:
            assert exc.code == 0
        out = capsys.readouterr().out
        assert "import markdown" in out or "{markdown,graph}" in out, out
        assert OLD_NAME not in out.lower(), out


def test_the_importer_keeps_no_legacy_origin_prefix():
    assert not hasattr(vault_import, "LEGACY_ORIGIN_PREFIXES")
    assert vault_import.ORIGIN_PREFIX == "markdown:"


def test_a_hosted_rerun_matches_only_the_markdown_origin(monkeypatch):
    notes = vault_import.read_vault(FIXTURE).notes
    hub = _Hub()
    listed = {"docs": [{"doc_id": "old" + str(i), "origin": OLD_NAME + ":" + n.rel, "title": n.title,
                        "content_hash": n.content_hash} for i, n in enumerate(notes)],
              "has_more": False}
    inner = hub.__call__

    def call(tool, args, **kw):
        if tool == "vinc_doc_list":
            hub.calls.append((tool, dict(args)))
            return listed
        return inner(tool, args, **kw)
    monkeypatch.setattr(remote_client, "call", call)
    monkeypatch.setattr(vault_import.time, "sleep", lambda s: None)
    code, report = _run(["--target", "account", "import", "markdown", str(FIXTURE), "--space", "team-x"])
    assert code == 0, report
    assert report["notes"]["written"] == len(notes) and report["notes"]["unchanged"] == 0
    puts = [args for tool, args in hub.calls if tool == "vinc_doc_put"]
    assert puts and all(args["origin"].startswith("markdown:") for args in puts)
