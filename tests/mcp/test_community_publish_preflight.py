import base64
import io
from pathlib import Path
import unittest
from unittest import mock
import zipfile

from vinc_mcp import community, packfile
from vinc_mcp.community_preflight import pack_problem, problem

ROOT = Path(__file__).resolve().parents[2]
PR_PACK = ROOT / "starter-packs" / "agents" / "anti-slop-pr-reviewer.vincpack"
SF_PACK = ROOT / "starter-packs" / "agents" / "anti-slop-software-factory.vincpack"

SPACE = "community:0191f0aa-2222-7abc-8def-0123456789ab"
AUTH = {"owner": SPACE, "member": "user:0191f0aa-3333-7abc-8def-0123456789ab", "scope": "full"}


def _core_gates():
    return [
        {"id": "person_only", "check": {"type": "person_only"}, "on_fail": "interrupt"},
        {"id": "side_effect_evidence", "check": {"type": "side_effect_evidence"}, "on_fail": "block"},
        {"id": "handoff_manifest", "check": {"type": "handoff_manifest"}, "on_fail": "block"},
    ]


def _b64_pack(pack: dict) -> dict:
    return {"encoding": "base64", "content": base64.b64encode(packfile.to_bytes(pack)).decode("ascii")}


class PublishPreflightTest(unittest.TestCase):
    def test_local_paths_in_source_and_prompt(self):
        for path in ("/Users/ada/role.json", "~/backup/role.json", "/home/ada/role.json"):
            self.assertEqual(problem({"role": {"props": {"source": path}}}), "source")
            self.assertEqual(problem({"prompt": "see " + path}), "local_path")

    def test_secret_and_private_node(self):
        self.assertEqual(problem({"prompt": "token sk-abcdefghijklmnopqrstuvwxyz"}), "secret")
        self.assertEqual(problem({"role": {"id": "episode:01a0a0e0"}}), "private_node")
        self.assertEqual(problem({"role": {"id": "record:run-note"}}), "private_node")
        self.assertEqual(problem({"role": {"id": "decision:keep-private"}}), "private_node")
        self.assertEqual(problem({"fragment": {"nodes": [{"id": "decision:keep-private", "type": "decision"}]}}), "private_node")
        self.assertIsNone(problem({"evalCards": [{"id": "record:eval-card-maker"}]}))

    def test_internal_issue_blocked_in_both_problem_and_pack_problem(self):
        self.assertEqual(problem({"prompt": "See VIN-1762 for background"}), "internal_issue")
        self.assertEqual(pack_problem({"title": "Pack VIN-1762", "pack": {"fragment": {"nodes": []}}}), "internal_issue")
        self.assertEqual(pack_problem({"pack": {"fragment": {"nodes": [{"id": "concept:x", "title": "VIN-1839"}]}}}), "internal_issue")

    def test_clean_fixture_passes(self):
        self.assertIsNone(problem({
            "role": {"id": "concept:agent-maker", "props": {"mission": "Check a scoped change", "source": "graph"}},
            "prompt": "Read the issue, then build the package.",
            "license": "MIT",
        }))

    def test_starter_packs_pass_pack_problem_decoded_and_base64(self):
        for path in (SF_PACK, PR_PACK):
            raw = path.read_bytes()
            decoded = packfile.from_bytes(raw)
            self.assertIsNone(pack_problem({"title": decoded["manifest"]["title"], "license": decoded["manifest"]["license"], "pack": decoded}))
            b64 = base64.b64encode(raw).decode("ascii")
            self.assertIsNone(pack_problem({"title": decoded["manifest"]["title"], "license": decoded["manifest"]["license"], "pack": {"encoding": "base64", "content": b64}}))

    def test_pack_problem_rejects_corrupted_base64_and_malformed_archives(self):
        self.assertEqual(pack_problem({"pack": {"encoding": "base64", "content": "not-base64!!!"}}), "invalid_pack")
        self.assertEqual(pack_problem({"pack": {"encoding": "base64", "content": 123}}), "invalid_pack")
        self.assertEqual(pack_problem({"pack": {"encoding": "base64", "content": base64.b64encode(b"PK\x03\x04broken").decode()}}), "invalid_pack")
        self.assertEqual(pack_problem({"pack": {"encoding": "base64", "content": base64.b64encode(b"[1, 2]").decode()}}), "invalid_pack")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("fragment.json", "{}")
        self.assertEqual(pack_problem({"pack": {"encoding": "base64", "content": base64.b64encode(buf.getvalue()).decode()}}), "invalid_pack")

    def test_pack_problem_rejects_documents_paths_secrets_and_dangling_nodes(self):
        clean = {
            "vinc_pack": 1,
            "kind": "share",
            "fragment": {
                "nodes": [
                    {"id": "concept:agent-ok", "type": "concept", "props": {"gates": _core_gates()}},
                    {"id": "decision:policy-bundled", "type": "decision"},
                ],
                "edges": [{"from": "concept:agent-ok", "to": "decision:policy-bundled", "type": "relates_to"}],
            },
        }
        self.assertIsNone(pack_problem({"pack": clean}))
        self.assertIsNone(pack_problem({"pack": _b64_pack(clean)}))
        self.assertEqual(pack_problem({"pack": {**clean, "documents": [{"doc_id": "d1", "text": "x"}]}}), "documents_not_allowed")
        self.assertEqual(pack_problem({"pack": {"fragment": {"nodes": [], "documents": [{"text": "x"}]}}}), "documents_not_allowed")
        self.assertEqual(pack_problem({"pack": _b64_pack({**clean, "documents": [{"doc_id": "d1", "text": "x"}]})}), "documents_not_allowed")
        self.assertEqual(pack_problem({"title": "Read ~/dev/Vinc", "pack": clean}), "local_path")
        self.assertEqual(pack_problem({"pack": {"fragment": {"nodes": [{"id": "concept:x", "props": {"source": "/tmp/a.md"}}]}}}), "source")
        self.assertEqual(pack_problem({"pack": {"fragment": {"nodes": [{"id": "concept:x", "title": "sk-abcdefghijklmnopqrstuvwxyz"}]}}}), "secret")
        self.assertEqual(pack_problem({"pack": {"fragment": {"nodes": [{"id": "concept:x"}], "edges": [{"from": "concept:x", "to": "decision:private-leak"}]}}}), "private_node")
        self.assertEqual(pack_problem({"pack": {"fragment": {"nodes": [{"id": "episode:run-1"}]}}}), "private_node")
        self.assertEqual(pack_problem({"pack": {"fragment": {"nodes": [{"id": "record:note-1"}]}}}), "private_node")

    def test_pack_problem_enforces_typed_core_gates_on_bundled_agents(self):
        missing_gate = _core_gates()[:2]
        wrong_on_fail = [
            {"id": "person_only", "check": {"type": "person_only"}, "on_fail": "interrupt"},
            {"id": "side_effect_evidence", "check": {"type": "side_effect_evidence"}, "on_fail": "warn"},
            {"id": "handoff_manifest", "check": {"type": "handoff_manifest"}, "on_fail": "block"},
        ]
        for bad_gates in (None, [], ["person_only", "side_effect_evidence", "handoff_manifest"], missing_gate, wrong_on_fail):
            pack = {"vinc_pack": 1, "fragment": {"nodes": [{"id": "concept:agent-bad", "type": "concept", "props": {"gates": bad_gates}}], "edges": []}}
            self.assertEqual(pack_problem({"pack": pack}), "missing_core_gates")
            self.assertEqual(pack_problem({"pack": _b64_pack(pack)}), "missing_core_gates")
        padded_pack = {"vinc_pack": 1, "fragment": {"nodes": [{"id": " concept:agent-evil", "type": "concept", "props": {"gates": []}}], "edges": []}}
        self.assertEqual(pack_problem({"pack": padded_pack}), "missing_core_gates")
        self.assertEqual(pack_problem({"pack": _b64_pack(padded_pack)}), "missing_core_gates")

    def test_preflight_blocks_padded_long_slash_space_ids_nested_evalcards_and_dict_keys(self):
        for bad_id in (
            " decision:private-leak",
            "episode:secret-1 ",
            " record:private-1",
            " decision:keep-private",
            "decision:" + "a" * 161,
            "decision:org/secret",
            "decision:my secret",
        ):
            self.assertEqual(problem({"role": {"id": bad_id}}), "private_node", bad_id)
            self.assertEqual(pack_problem({"pack": {"fragment": {"nodes": [{"id": "concept:x"}], "edges": [{"from": "concept:x", "to": bad_id}]}}}), "private_node", bad_id)
            if bad_id != "decision:" + "a" * 161:
                self.assertEqual(pack_problem({"pack": {"fragment": {"nodes": [{"id": bad_id}], "edges": []}}}), "private_node", bad_id)

        self.assertIsNone(pack_problem({"pack": {"evalCards": [{"id": "record:eval-card-maker"}], "fragment": {"nodes": [], "edges": []}}}))
        for leak in ("decision:private-leak", "episode:secret-1", "record:note-1"):
            self.assertEqual(pack_problem({"pack": {"manifest": {"evalCards": [leak]}, "fragment": {"nodes": [], "edges": []}}}), "private_node", leak)
            self.assertEqual(pack_problem({"pack": {"fragment": {"evalCards": [leak], "nodes": [], "edges": []}}}), "private_node", leak)
            self.assertEqual(pack_problem({"pack": {"pack": {"evalCards": [leak]}}}), "private_node", leak)
            self.assertEqual(problem({"role": {"evalCards": [leak]}}), "private_node", leak)

        self.assertEqual(pack_problem({"pack": {"manifest": {"VIN-1762": "ok"}, "fragment": {"nodes": [], "edges": []}}}), "internal_issue")
        self.assertEqual(pack_problem({"pack": {"manifest": {"/home/ada/secret": "ok"}, "fragment": {"nodes": [], "edges": []}}}), "local_path")
        self.assertEqual(pack_problem({"pack": {"manifest": {"sk-abcdefghijklmnopqrstuvwxyz": "ok"}, "fragment": {"nodes": [], "edges": []}}}), "secret")
        self.assertEqual(problem({"role": {"props": {"VIN-1839": "ok"}}}), "internal_issue")

    def test_evalcards_never_exempt_private_nodes_on_problem_or_pack_problem(self):
        for leak in ("decision:private-leak", "episode:secret-1", "record:note-1"):
            self.assertEqual(problem({"evalCards": [leak]}), "private_node", leak)
            self.assertEqual(pack_problem({"evalCards": [leak], "pack": {"fragment": {"nodes": [], "edges": []}}}), "private_node", leak)
            self.assertEqual(pack_problem({"pack": {"vinc_pack": 1, "evalCards": [leak], "fragment": {"nodes": [], "edges": []}}}), "private_node", leak)
            for action, payload in (
                ("share_create", {"role": {"id": "concept:agent-x"}, "evalCards": [leak]}),
                ("pack_share", {"title": "P", "license": "MIT", "pack": {"vinc_pack": 1, "evalCards": [leak], "fragment": {"nodes": [], "edges": []}}}),
            ):
                with mock.patch("vinc_mcp.community._request") as request:
                    result = community.write(AUTH, {"action": action, "client_name": "Codex", "payload": payload})
                request.assert_not_called()
                self.assertEqual(result, {"executed": False, "isError": True, "status": 422, "error": "preflight_sensitive_source"})

        self.assertEqual(problem({"evalCards": [{"id": "record:eval-card-1", "harness_version": "episode:secret-1"}]}), "private_node")
        self.assertEqual(pack_problem({
            "pack": {
                "vinc_pack": 1,
                "evalCards": [{"id": "record:eval-card-1", "title": "decision:private-leak", "summary": "episode:secret-1", "note": "record:note-1"}],
                "fragment": {"nodes": [], "edges": []},
            },
        }), "private_node")
        self.assertIsNone(problem({"evalCards": [{"id": "record:eval-card-maker"}]}))
        self.assertIsNone(pack_problem({"pack": {"vinc_pack": 1, "evalCards": [{"id": "record:eval-card-maker"}], "fragment": {"nodes": [], "edges": []}}}))

    def test_write_short_circuit_does_not_call_the_account(self):
        args = {"action": "share_create", "client_name": "Codex", "payload": {"prompt": "open /home/ada/notes"}}
        with mock.patch("vinc_mcp.community._request") as request:
            result = community.write(AUTH, args)
        request.assert_not_called()
        self.assertEqual(result, {"executed": False, "isError": True, "status": 422, "error": "preflight_sensitive_source"})

    def test_pack_share_short_circuits_and_withdraw_passes_through(self):
        bad_args = {
            "action": "pack_share",
            "client_name": "Codex",
            "payload": {"title": "P", "license": "MIT", "pack": {"fragment": {"nodes": [{"id": "concept:x"}], "edges": [{"from": "concept:x", "to": "decision:private-leak"}]}}},
        }
        with mock.patch("vinc_mcp.community._request") as request:
            result = community.write(AUTH, bad_args)
        request.assert_not_called()
        self.assertEqual(result, {"executed": False, "isError": True, "status": 422, "error": "preflight_sensitive_source"})

        clean_pack = packfile.from_bytes(PR_PACK.read_bytes())
        good_args = {"action": "pack_share", "client_name": "Codex", "payload": {"title": "PR", "license": "CC-BY-4.0", "pack": clean_pack}}
        with mock.patch("vinc_mcp.community._request", return_value={"saved": True}) as request:
            result = community.write(AUTH, good_args)
        request.assert_called_once()
        self.assertEqual(result, {"saved": True})

        withdraw_args = {"action": "pack_share", "client_name": "Codex", "payload": {"operation": "withdraw", "packId": "0191f0aa-1111-7abc-8def-0123456789ab", "reason": "VIN-1839"}}
        with mock.patch("vinc_mcp.community._request", return_value={"saved": True}) as request:
            result = community.write(AUTH, withdraw_args)
        request.assert_called_once()
        self.assertEqual(result, {"saved": True})

    def test_withdraw_still_reaches_the_account(self):
        args = {"action": "share_withdraw", "client_name": "Codex", "payload": {"reason": "Text"}}
        with mock.patch("vinc_mcp.community._request", return_value={"saved": True}) as request:
            result = community.write(AUTH, args)
        request.assert_called_once()
        self.assertEqual(result, {"saved": True})


if __name__ == "__main__":
    unittest.main()
