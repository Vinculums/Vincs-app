import unittest

from _src import read


class PanelEditing(unittest.TestCase):
    def test_doc_put_carries_the_hash_it_read(self):
        api = read("api")
        self.assertIn("expected_content_hash: expectedContentHash", api)
        ed = read("doc-editor")
        self.assertIn("force ? undefined : hash || undefined", ed)
        self.assertIn('res.error === "write_conflict"', ed)


if __name__ == "__main__":
    unittest.main()
