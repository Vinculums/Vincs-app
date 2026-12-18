from __future__ import annotations

import re
import sys
import unittest

from _src import ROOT, SRC

sys.path.insert(0, str(ROOT))
from api import eval_cards, events, role_contract  # noqa: E402
from store import domain_hierarchy, hub_contract  # noqa: E402


def text(rel: str) -> str:
    return (SRC / rel).read_text(encoding="utf-8")


def ts_consts(rel: str) -> dict[str, str]:
    return dict(re.findall(r'^export const (\w+) = "([^"]*)";', text(rel), re.M))


class AgentKnowledgeMatchesTheServer(unittest.TestCase):
    def test_prefixes(self) -> None:
        ids = ts_consts("agent-ids.ts")
        client = {ids[k] for k in ("AGENT_ID_PREFIX", "PROCEDURE_ID_PREFIX", "POLICY_ID_PREFIX",
                                   "EVAL_CARD_ID_PREFIX", "RUN_ID_PREFIX")}
        server = {hub_contract.ROLE_ID_PREFIX, role_contract.PROCEDURE_PREFIX, role_contract.POLICY_PREFIX,
                  eval_cards.CARD_PREFIX, events.EVAL_CARD_PREFIX, events.RUN_PREFIX}
        self.assertEqual(client, server)
        src = text("agent-knowledge.ts")
        for k in ("AGENT_ID_PREFIX", "PROCEDURE_ID_PREFIX", "POLICY_ID_PREFIX", "EVAL_CARD_ID_PREFIX", "RUN_ID_PREFIX"):
            self.assertIn(k, src)
        self.assertNotRegex(src, r'"(concept|decision|record|episode):')

    def test_reserved_topics(self) -> None:
        found = re.search(r"export const AGENT_TOPICS = \[([^\]]*)\]", text("agent-roster.ts"))
        assert found is not None
        client = tuple(re.findall(r'"([^"]+)"', found.group(1)))
        self.assertEqual(client, domain_hierarchy.RESERVED_TOPICS)
        self.assertEqual(client, hub_contract.ROLE_TOPICS)
        self.assertIn("AGENT_TOPICS", text("agent-knowledge.ts"))


if __name__ == "__main__":
    unittest.main()
