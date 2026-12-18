from __future__ import annotations

import re
import unittest

from _src import func, read

VIEW = read("view")
API = read("api")
BASICS = read("node-basics")


EDITOR = func(VIEW, "openPropsEditor")
SAVE = EDITOR[EDITOR.index("async function save()"):]
BASICS_SAVE = BASICS[BASICS.index("async function save()"):]


class Contract(unittest.TestCase):
    def test_edit_node_sends_the_read_revision_and_the_view_owner(self):
        m = re.search(r"editNode: \(node: .*?\n(.*?)\n", API, re.S)
        assert m, "api.editNode 가 없다"
        body = m.group(1)
        self.assertIn('call("/ingest/fragment"', body)
        self.assertIn("expected_rev: rev", body)
        self.assertIn("owner: cfg.owner", body)

    def test_conflict_reads_both_the_200_envelope_and_a_409(self):
        fn = func(API, "isWriteConflict")
        for needle in ('r?.status === "conflict"', "r?.status === 409",
                       '"write_conflict"', '"preview_conflict"'):
            self.assertIn(needle, fn)


class Save(unittest.TestCase):
    def test_the_server_checks_the_revision_not_a_client_reread(self):
        self.assertNotIn("api.nodeContext(", SAVE)
        self.assertNotIn("api.ingestFragment(", SAVE)
        self.assertIn("meta.rev ?? 0", SAVE)
        self.assertIn("api.editNode(", SAVE)

    def test_sends_a_patch_of_the_changed_keys_with_id_and_kind_and_no_owner(self):
        self.assertIn("propsPatchOf(props, next)", SAVE)
        call = SAVE[SAVE.index("api.editNode("):SAVE.index("meta.rev ?? 0")]
        self.assertIn("props_patch: patch", call)
        self.assertIn("{ props: next }", call)
        self.assertIn("type: meta.kind", call)
        self.assertNotIn("owner", call)

    def test_a_conflict_offers_reload_instead_of_failing(self):
        self.assertIn("V.propsConflict", EDITOR)
        self.assertIn("if (isWriteConflict(res)) { conflict(); return; }", SAVE)
        self.assertIn("if (isWriteConflict(err)) { conflict(); return; }", SAVE)

    def test_reads_merged_instead_of_trusting_the_call(self):
        self.assertIn("res?.merged?.nodes?.matched", EDITOR)
        self.assertIn("res?.warnings", EDITOR)

    def test_redraws_from_a_fresh_read_and_refreshes_the_agent_list(self):
        self.assertEqual(EDITOR.count("host.reloadNode(nd)"), 2)
        self.assertIn("reloadNode: (nd) => { ctxCache = null; return loadNodeSource(nd); }", VIEW)
        self.assertIn("refreshLnb({ quiet: true })", EDITOR)


class Basics(unittest.TestCase):
    def test_the_note_goes_as_a_single_key_patch(self):
        self.assertIn("node.props_patch = { note: next.oneLiner || null }", BASICS_SAVE)
        self.assertNotIn("fresh.props", BASICS_SAVE)
        self.assertNotIn("node.props =", BASICS_SAVE)

    def test_the_server_checks_the_revision(self):
        self.assertNotIn("api.nodeContext(", BASICS_SAVE)
        self.assertIn("api.editNode(node, src.rev ?? 0)", BASICS_SAVE)
        self.assertIn("if (isWriteConflict(res)) { conflict(); return; }", BASICS_SAVE)
        self.assertIn("COPY.ui.viewx.propsConflict", BASICS_SAVE)


if __name__ == "__main__":
    unittest.main()
