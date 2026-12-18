from __future__ import annotations

import re
import unittest

from _src import func, read

API = read("api")
VIEW = read("view")
DOC_DELETE = read("doc-delete")


class Api(unittest.TestCase):
    def test_preview_is_a_dry_run_that_keeps_only_a_complete_digest(self):
        fn = func(API, "previewDelete")
        self.assertIn("dry_run: true", fn)
        self.assertIn("crypto.randomUUID()", fn)
        self.assertIn("p.preview_complete", fn)
        self.assertIn("guard.preview_digest = p.preview_digest", fn)

    def test_apply_carries_the_guard_and_retries_only_a_lost_response(self):
        fn = func(API, "applyDelete")
        self.assertIn("...(guard || {})", fn)
        self.assertIn("status === 0 || status === 502 || status === 504", fn)
        self.assertEqual(fn.count("send()"), 2)

    def test_every_delete_route_has_a_preview_and_a_guarded_apply(self):
        for path, preview, apply in (("/delete", "previewDeleteNode", "deleteNode"),
                                     ("/delete-edge", "previewDeleteEdge", "deleteEdge"),
                                     ("/doc/delete", "previewDocDelete", "docDelete")):
            p = re.escape(path)
            self.assertIsNotNone(re.search(rf'(?s){preview}: \(.*?previewDelete\("{p}"', API), path)
            self.assertIsNotNone(re.search(
                rf'(?s){apply}: \([^)]*guard\?: DeleteGuard.*?applyDelete\("{p}"', API), path)


class CallSites(unittest.TestCase):
    def test_node_and_edge_deletes_preview_while_the_confirmation_is_open(self):
        previews = [m.start() for m in re.finditer(r"api\.previewDelete(Node|Edge)\(", VIEW)]
        applies = [m.start() for m in re.finditer(r"api\.delete(Node|Edge)\(", VIEW)]
        self.assertEqual(len(previews), 3)
        self.assertEqual(len(applies), 3)
        self.assertEqual(len(re.findall(r"api\.delete(Node|Edge)\([^)]*await guard\)", VIEW)), 3)
        for p, a in zip(previews, applies):
            between = VIEW[p:a]
            self.assertLess(p, a)
            self.assertIn("confirmDestructive(", between)

    def test_document_delete_previews_after_saving_has_paused(self):
        fn = DOC_DELETE[DOC_DELETE.index("export async function deleteDocument("):]
        self.assertLess(fn.index("api.previewDocDelete("), fn.index("api.docDelete("))
        self.assertIn("api.docDelete(owner, id, scope, guard)", fn)


class WriteSignal(unittest.TestCase):
    def test_all_three_planes_announce_writes(self):
        account = func(API, "accountCall")
        self.assertIn('if (method === "POST") announceWrite(path, body);', account)
        local = func(API, "localCall")
        self.assertIn("if (isWrite) announceWrite(path, body);", local)
        self.assertNotIn("!WEB && !path.startsWith", local)

    def test_previews_and_sync_machinery_are_not_writes(self):
        fn = func(API, "announceWrite")
        self.assertIn("dry_run === true", fn)
        self.assertIn('path.startsWith("/sync")', fn)
        self.assertIn('path.startsWith("/connect/")', fn)
        self.assertIn('new CustomEvent("vinc:write")', fn)


if __name__ == "__main__":
    unittest.main()
