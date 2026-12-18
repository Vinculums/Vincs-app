from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

from api import fragment as frag
from api import row_ingest, space_policy, type_contract
from test_row_ingest import CAL_CSV, CAL_MAP, OWNER, _Store

PLANTS = ("code,name,family\n"
          "p1,Basil,Lamiaceae\n"
          "p2,Mint,Lamiaceae\n")

PLANT_MAP = {"id": "entity:plant-{code}", "title": "{name}", "topic": "garden/plants", "type": "plant",
             "props": {"family": "family"}}

RATIFY = {"decided_by": "owner", "source": "owner said so", "why": "we track plants", "valid_from": "2026-12-03"}


def _policy(**props):
    return {"id": space_policy.POLICY_ID, "type": "concept", "title": "Space policy",
            "props": {"source": "owner", "deciders": ["owner"], **props}}


class Entities(_Store):
    def setUp(self):
        super().setUp()
        space_policy._CACHE.clear()

    def write(self, nodes):
        status, res = self.app.write_ingest({"owner": OWNER, "nodes": nodes, "edges": []})
        self.assertEqual(200, status, res)
        space_policy._CACHE.clear()
        return res

    def ratify(self, name):
        self.write([_policy(), {"id": type_contract.type_id(name), "type": "concept", "title": name,
                                "props": {"definition": name}}])
        status, res = self.app.write_type_ratify({"owner": OWNER, "name": name, "_ratify_origin": "local_owner",
                                                  **RATIFY})
        self.assertEqual(200, status, res)
        self.assertNotIn("partial", res)

    def test_map_type_writes_each_row_as_an_entity_of_that_type(self):
        self.ratify("plant")
        res = self.rows(format="csv", text=PLANTS, map=PLANT_MAP)
        self.assertTrue(res["executed"], res)
        self.assertEqual({"total": 2, "written": 2, "rejected": [], "rejected_count": 0}, res["rows"])
        self.assertTrue(res["type"]["ratified"])
        rows = self.store.run("MATCH (e:Entity) WHERE e.owner_id = $o RETURN e.entity_id AS id, e.types AS t, "
                              "e.title AS title ORDER BY id", {"o": OWNER})
        got = [(type_contract._id(r["id"]), list(r["t"]), r["title"]) for r in rows]
        self.assertEqual([("entity:plant-p1", ["plant"], "Basil"), ("entity:plant-p2", ["plant"], "Mint")], got)
        self.assertFalse([w for w in res.get("warnings", []) if w.startswith("unratified_type")])

    def test_a_new_type_is_written_and_active_and_the_dry_run_names_it(self):
        dry = self.rows(format="csv", text=PLANTS, map=PLANT_MAP, dry_run=True)
        self.assertEqual((True, ["plant"]), (dry["executed"], dry["unratified"]))
        res = self.rows(format="csv", text=PLANTS, map=PLANT_MAP)
        self.assertTrue(res["executed"], res)
        self.assertNotIn("partial", res)
        self.assertEqual(2, res["rows"]["written"])
        self.assertTrue([w for w in res["warnings"] if w.startswith("new_type: type 'plant'")])
        self.assertIn(type_contract.type_id("plant"), type_contract.load(self.store, OWNER).ratified)

    def test_under_type_checks_refuse_a_new_node_type_and_relation_are_still_written(self):
        self.ratify("plant")
        self.write([_policy(type_checks="refuse")])
        mapping = {**PLANT_MAP, "fragment": {
            "nodes": [{"id": "entity:bed-a", "type": "bed", "title": "Bed A"}],
            "edges": [{"from": "entity:bed-a", "to": "entity:plant-p1", "type": "grows"}]}}
        res = self.rows(format="csv", text=PLANTS, map=mapping)
        self.assertTrue(res["executed"], res)
        self.assertTrue(self.node("entity:plant-p1")["found"])
        self.assertTrue(self.node("entity:bed-a")["found"])
        active = type_contract.load(self.store, OWNER).ratified
        self.assertIn(type_contract.type_id("bed"), active)
        self.assertIn(type_contract.relation_id("grows"), active)

    def test_rest_answers_type_refusals_as_conflicts_with_their_details(self):
        from vinc_mcp.http_server import MCPHTTPApp, make_server

        def verify(key, space=None):
            return {"owner": OWNER, "scope": "full", "plan": "free"} if key == "vinc_sk_good" else None

        server = make_server(MCPHTTPApp(self.bridge, verify_key=verify), "127.0.0.1", 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}"

        def post(body):
            req = urllib.request.Request(base + "/v1/records/rows", data=json.dumps(body).encode(), method="POST",
                                         headers={"Content-Type": "application/json",
                                                  "Authorization": "Bearer vinc_sk_good"})
            try:
                response = urllib.request.urlopen(req, timeout=60)
            except urllib.error.HTTPError as exc:
                response = exc
            with response:
                return response.status, json.loads(response.read())

        try:
            self.ratify("plant")
            status, got = post({"format": "csv", "text": PLANTS,
                                "map": {**PLANT_MAP, "type": "plants", "align": "strict"}})
            details = got["error"]["details"]
            self.assertEqual((409, "conflict", "type_not_aligned", ["plant"]),
                             (status, got["error"]["code"], details["error"], details["type"]["nearest"]))
            self.assertFalse(self.node("entity:plant-p1")["found"])
            status, got = post({"format": "csv", "text": PLANTS, "map": PLANT_MAP})
            self.assertEqual((200, True, True), (status, got["executed"], got["type"]["ratified"]))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_align_strict_refuses_a_near_miss_and_suggest_names_it(self):
        self.ratify("plant")
        near = {**PLANT_MAP, "type": "plants", "align": "strict"}
        res = self.rows(format="csv", text=PLANTS, map=near, dry_run=True)
        self.assertEqual(("type_not_aligned", ["plant"]), (res["error"], res["type"]["nearest"]))
        res = self.rows(format="csv", text=PLANTS, map={**near, "align": "suggest"}, dry_run=True)
        self.assertEqual((True, ["plant"], ["plants"]), (res["executed"], res["type"]["nearest"], res["unratified"]))
        res = self.rows(format="csv", text=PLANTS, map={**PLANT_MAP, "type": "invoice", "align": "strict"},
                        dry_run=True)
        self.assertEqual((True, []), (res["executed"], res["type"]["nearest"]))

    def test_an_unauthored_write_is_exempt_from_type_checks_refuse(self):
        self.write([_policy(type_checks="refuse")])
        res = frag.merge_fragment({"owner": OWNER, "nodes": [{"id": "entity:plant-x", "type": "plant",
                                                               "title": "X", "types": ["plant"]}], "edges": []},
                                  store=self.store, authored=False)
        self.assertFalse([w for w in res.get("warnings", []) if w.startswith("unratified_type")])
        self.assertTrue(self.node("entity:plant-x")["found"])


class MapChecks(_Store):
    def refusal(self, mapping):
        res = self.rows(format="csv", text=PLANTS, map=mapping)
        self.assertEqual((False, "invalid_map"), (res["executed"], res["error"]))
        return res["note"]

    def test_a_typed_map_is_checked_before_any_row(self):
        self.assertIn("built-in kind", self.refusal({**PLANT_MAP, "type": "Record"}))
        self.assertIn("fixed prefix", self.refusal({**PLANT_MAP, "id": "record:{code}"}))
        self.assertIn("fixed prefix", self.refusal({**PLANT_MAP, "id": "{code}"}))
        self.assertIn("fixed prefix", self.refusal({**PLANT_MAP, "id": "Concept:{code}"}))
        self.assertIn("suggest or strict", self.refusal({**PLANT_MAP, "align": "loose"}))
        self.assertIn("type name", self.refusal({**PLANT_MAP, "type": "{family}"}))
        self.assertIn("needs map.type", self.refusal({k: v for k, v in {**PLANT_MAP, "id": "record:{code}",
                                                                         "align": "strict"}.items()
                                                      if k != "type"}))


class Golden(_Store):
    def test_a_map_without_type_still_converts_to_the_same_records(self):
        got = row_ingest.convert({"format": "csv", "text": CAL_CSV, "map": CAL_MAP})
        rows = got["fragment"]["nodes"][2:]
        self.assertEqual([
            {"id": "record:cal-moisture-sensor-1-dry_raw-2026-10-25", "type": "record",
             "title": "moisture-sensor-1 dry_raw on pot-A: 512", "domain": "sprout/firmware/calibration",
             "props": {"entity": "moisture-sensor-1", "predicate": "dry_raw", "scope": "pot-A", "value": 512,
                       "measured_at": "2026-10-25", "subject_path": "sprout:firmware/include/calibration.h"},
             "valid_from": "2026-10-25"},
            {"id": "record:cal-moisture-sensor-1-wet_raw-2026-10-25", "type": "record",
             "title": "moisture-sensor-1 wet_raw on pot-A: 301", "domain": "sprout/firmware/calibration",
             "props": {"entity": "moisture-sensor-1", "predicate": "wet_raw", "scope": "pot-A", "value": 301,
                       "measured_at": "2026-10-25", "subject_path": "sprout:firmware/include/calibration.h"},
             "valid_from": "2026-10-25"}], rows)
        self.assertEqual({"total": 2, "written": 2, "rejected": [], "rejected_count": 0}, got["rows"])
        res = self.rows(format="csv", text=CAL_CSV, map=CAL_MAP, dry_run=True)
        self.assertNotIn("type", res)
        self.assertNotIn("unratified", res)
