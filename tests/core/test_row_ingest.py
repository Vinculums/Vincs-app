from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from api import neighbors, query_base, row_ingest
from api.cli_tools import _InProcessBridge, tool_request
from test_decision_type import _fresh_store, _restore
from vinc_mcp import tools

OWNER = "user:rows-synthetic"

CAL_CSV = ("sensor,predicate,value,measured_at\n"
           "moisture-sensor-1,dry_raw,512,2026-10-25T08:00:00Z\n"
           "moisture-sensor-1,wet_raw,301,2026-10-25\n")

CAL_MAP = {
    "id": "record:cal-{sensor}-{predicate}-2026-10-25",
    "title": "{sensor} {predicate} on pot-A: {value}",
    "topic": "sprout/firmware/calibration",
    "props": {"entity": "sensor", "predicate": "predicate", "scope": {"const": "pot-A"},
              "value": {"column": "value", "type": "integer", "required": True},
              "measured_at": {"template": "2026-10-25"},
              "subject_path": {"const": "sprout:firmware/include/calibration.h"}},
    "valid_from": {"column": "measured_at", "truncate": "day"},
    "links": [{"type": "relates_to", "to": "concept:soil-moisture-sensing",
               "evidence": "calibration session, line {_line}"}],
    "fragment": {
        "nodes": [
            {"id": "concept:soil-moisture-sensing", "type": "concept", "title": "Soil moisture sensing",
             "domain": "sprout/firmware"},
            {"id": "episode:calibration-session-2026-10-25", "type": "episode",
             "title": "Calibration session: moisture sensor 1 in pot A, board rev B",
             "domain": "sprout/firmware/calibration", "date": "2026-10-25",
             "summary": "Calibration session: moisture sensor 1 in pot A, board rev B."}],
        "edges": [{"from": "episode:calibration-session-2026-10-25", "to": "concept:soil-moisture-sensing",
                   "type": "about", "evidence": "calibration session"}]},
}

DAILY_NDJSON = "\n".join(json.dumps(row) for row in (
    {"day": "2026-11-01", "summary": "12 errors, 1 deploy", "metrics": {"http_5xx": 12, "deploys": 1},
     "sha256": "a" * 64, "bytes": 2048, "complete": True},
    {"day": "2026-11-02", "summary": "40 errors, 0 deploys", "metrics": {"http_5xx": 40, "deploys": 0},
     "sha256": "b" * 64, "bytes": 4096, "complete": False},
)) + "\n"

DAILY_MAP = {
    "id": "record:sprout-log-backend-{day}",
    "title": "Sprout backend on {day}: {summary}",
    "topic": "sprout/ops/log/backend",
    "valid_from": "day", "content_time": "day",
    "props": {"claim_kind": {"const": "result"}, "source": {"const": "backend"}, "day": "day",
              "metrics": {"column": "metrics", "type": "json", "required": True},
              "complete": {"column": "complete", "type": "boolean"},
              "raw_ref": {"sha256": "sha256", "bytes": {"column": "bytes", "type": "integer"}}},
    "links": [{"type": "relates_to", "to": "concept:sprout-service-backend",
               "evidence": "Daily digest of the backend log."}],
    "fragment": {"nodes": [{"id": "concept:sprout-service-backend", "type": "concept",
                            "title": "Sprout backend", "domain": "sprout/ops/log",
                            "one_liner": "The Sprout backend log source."}]},
}

WEEKLY_CSV = ("week,start,end,count,replaces\n"
              "2026-w44,2026-10-26,2026-11-02,273,\n"
              "2026-w45,2026-11-02,,455,2026-w44\n")

WEEKLY_MAP = {
    "id": "record:sprout-backend-weekly-5xx-{week}",
    "title": "Sprout backend 5xx responses, week {week}: {count}",
    "topic": "sprout/ops/log/backend",
    "valid_from": "start", "valid_until": "end",
    "props": {"entity": {"const": "sprout-backend"}, "predicate": {"const": "http_5xx_per_week"},
              "scope": {"const": "all endpoints"}, "value": {"column": "count", "type": "number"},
              "window": "week"},
    "links": [{"type": "supersedes", "to": "record:sprout-backend-weekly-5xx-{replaces}",
               "evidence": "The {week} count replaces the {replaces} count."}],
}


class _Store(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict("os.environ", {"VINC_DURABLE_ACK": "off", "VINC_TOPIC_CONVERSION": "0",
                                             "VINC_STORE_SNAPSHOT": ""})
        self.env.start()
        self.store, self.keep = _fresh_store()
        from api.server import VincApp
        self.app = VincApp(store=self.store)
        self.bridge = _InProcessBridge(self.app)
        self.bridge.owner = OWNER

    def tearDown(self):
        self.app.jobs.shutdown()
        self.store.close()
        _restore(self.keep)
        self.env.stop()

    def rows(self, **args):
        return tools.call("vinc_ingest_rows", args, self.bridge)

    def node(self, nid):
        return query_base.node(nid, owner=OWNER, store=self.store)

    def links(self, nid):
        got = neighbors.neighbors(nid, owner=OWNER, store=self.store)
        return {(n["rel"], n["dir"], n["id"]) for n in got.get("neighbors", [])}


class CalibrationAndLinks(_Store):
    def test_csv_rows_become_records_that_match_the_map(self):
        got = self.rows(format="csv", text=CAL_CSV, map=CAL_MAP, operation_id=str(uuid4()))
        self.assertTrue(got["executed"], got)
        self.assertEqual({"total": 2, "written": 2, "rejected": [], "rejected_count": 0}, got["rows"])
        self.assertNotIn("partial", {k for k, v in got.items() if v is True})
        dry = self.node("record:cal-moisture-sensor-1-dry_raw-2026-10-25")["node"]
        self.assertEqual("moisture-sensor-1 dry_raw on pot-A: 512", dry["title"])
        self.assertEqual("sprout/firmware/calibration", dry["domain"])
        self.assertEqual("2026-10-25", dry["valid_from"])
        props = dry["props"] if isinstance(dry["props"], dict) else json.loads(dry["props"])
        self.assertEqual({"entity": "moisture-sensor-1", "predicate": "dry_raw", "scope": "pot-A", "value": 512,
                          "measured_at": "2026-10-25",
                          "subject_path": "sprout:firmware/include/calibration.h"}, props)
        self.assertIn(("ATTACHES_TO", "out", "concept:soil-moisture-sensing"),
                      self.links("record:cal-moisture-sensor-1-wet_raw-2026-10-25"))
        self.assertTrue(self.node("episode:calibration-session-2026-10-25")["found"])
        self.assertIn(("ABOUT", "out", "concept:soil-moisture-sensing"),
                      self.links("episode:calibration-session-2026-10-25"))
        self.assertEqual(1, len([r for r in got["receipt"]["result"]["targets"]
                                 if r["id"] == "episode:calibration-session-2026-10-25"]))

    def test_a_map_with_about_is_refused_and_nothing_is_written(self):
        about = {**CAL_MAP, "links": [{"type": "about", "to": "concept:soil-moisture-sensing"}]}
        got = self.rows(format="csv", text=CAL_CSV, map=about)
        self.assertEqual(("invalid_map", row_ingest.ABOUT_NOTE), (got["error"], got["note"]))
        self.assertFalse(self.node("record:cal-moisture-sensor-1-dry_raw-2026-10-25")["found"])
        self.assertFalse(self.node("concept:soil-moisture-sensing")["found"])
        from_record = {**CAL_MAP, "fragment": {"edges": [
            {"from": "record:x", "to": "concept:soil-moisture-sensing", "type": "about"}]}}
        self.assertEqual("invalid_map", self.rows(format="csv", text=CAL_CSV, map=from_record)["error"])

    def test_weekly_supersedes_is_stored_record_to_record_with_evidence(self):
        got = self.rows(format="csv", text=WEEKLY_CSV, map=WEEKLY_MAP)
        self.assertTrue(got["executed"], got)
        self.assertEqual(2, got["rows"]["written"])
        old = self.node("record:sprout-backend-weekly-5xx-2026-w44")["node"]
        new = self.node("record:sprout-backend-weekly-5xx-2026-w45")["node"]
        self.assertEqual(("2026-10-26", "2026-11-02"), (old["valid_from"], old["valid_until"]))
        self.assertEqual("2026-11-02", new["valid_from"])
        self.assertFalse(new["valid_until"])
        self.assertIn(("SUPERSEDES", "out", "record:sprout-backend-weekly-5xx-2026-w44"),
                      self.links("record:sprout-backend-weekly-5xx-2026-w45"))
        edges = neighbors.node_edges(new["id"], owner=OWNER, dir="out", store=self.store)["edges"]
        self.assertEqual(["The 2026-w45 count replaces the 2026-w44 count."],
                         [e.get("evidence") for e in edges if e.get("to") == old["id"]], edges)

    def test_a_link_whose_target_names_an_empty_column_is_skipped_and_the_row_still_lands(self):
        got = self.rows(format="csv", text=WEEKLY_CSV, map=WEEKLY_MAP)
        self.assertTrue(got["executed"], got)
        self.assertEqual(2, got["rows"]["written"])
        self.assertFalse([w for w in got.get("warnings") or [] if not w.startswith(("[S5] ", "[S12] "))], got)
        first = neighbors.node_edges("record:sprout-backend-weekly-5xx-2026-w44", owner=OWNER, dir="out",
                                     store=self.store)["edges"]
        self.assertEqual([], [e for e in first if e.get("type") == "SUPERSEDES"], first)
        self.assertFalse(self.node("record:sprout-backend-weekly-5xx-")["found"])

    def test_evidence_is_required_only_for_a_link_that_is_kept(self):
        mapping = row_ingest.check_map({
            "id": "record:s-{k}", "title": "{k}", "topic": "t",
            "links": [{"type": "supersedes", "to": "record:s-{old}", "evidence": "{why}"}]})
        with self.assertRaises(row_ingest._Bad) as bad:
            row_ingest._record(mapping, {"k": "2", "old": "1", "why": ""}, 3)
        self.assertEqual("evidence_required", bad.exception.reason)
        node, edges = row_ingest._record(mapping, {"k": "1", "old": "", "why": ""}, 2)
        self.assertEqual(("record:s-1", []), (node["id"], edges))

    def test_a_link_whose_target_column_is_missing_from_the_row_is_skipped(self):
        rows = ('{"week": "2026-w44", "start": "2026-10-26", "end": "2026-11-02", "count": 273}\n'
                '{"week": "2026-w45", "start": "2026-11-02", "end": null, "count": 455, "replaces": "2026-w44"}\n')
        node_a, edges_a = row_ingest._record(row_ingest.check_map(WEEKLY_MAP), json.loads(rows.splitlines()[0]), 1)
        node_b, edges_b = row_ingest._record(row_ingest.check_map(WEEKLY_MAP), json.loads(rows.splitlines()[1]), 2)
        self.assertEqual("record:sprout-backend-weekly-5xx-2026-w44", node_a["id"])
        self.assertEqual([], edges_a)
        self.assertEqual([("record:sprout-backend-weekly-5xx-2026-w45", "record:sprout-backend-weekly-5xx-2026-w44")],
                         [(e["from"], e["to"]) for e in edges_b])


class DailyNdjson(_Store):
    def test_ndjson_keeps_json_types_and_the_source_concept_lands_in_the_same_call(self):
        got = self.rows(format="ndjson", text=DAILY_NDJSON, map=DAILY_MAP, operation_id=str(uuid4()))
        self.assertTrue(got["executed"], got)
        self.assertEqual(3, got["merged"]["nodes"]["created"])
        day = self.node("record:sprout-log-backend-2026-11-02")["node"]
        props = day["props"] if isinstance(day["props"], dict) else json.loads(day["props"])
        self.assertEqual({"http_5xx": 40, "deploys": 0}, props["metrics"])
        self.assertIs(False, props["complete"])
        self.assertEqual({"sha256": "b" * 64, "bytes": 4096}, props["raw_ref"])
        self.assertEqual(("2026-11-02", "2026-11-02"), (day["valid_from"], day["content_time"]))
        self.assertIn(("ATTACHES_TO", "out", "concept:sprout-service-backend"),
                      self.links("record:sprout-log-backend-2026-11-01"))

    def test_dry_run_writes_nothing_and_returns_the_report_and_a_sample(self):
        got = self.rows(format="ndjson", text=DAILY_NDJSON, map=DAILY_MAP, dry_run=True)
        self.assertEqual((True, True), (got["executed"], got["dry_run"]))
        self.assertEqual({"nodes": 3, "edges": 2}, got["would_write"])
        self.assertEqual(2, got["rows"]["written"])
        self.assertEqual("concept:sprout-service-backend", got["sample"][0]["id"])
        self.assertFalse(self.node("record:sprout-log-backend-2026-11-01")["found"])
        self.assertFalse(self.node("concept:sprout-service-backend")["found"])
        many = "\n".join(json.dumps({"day": f"2026-11-{i % 28 + 1:02d}", "n": i, "summary": "x",
                                     "metrics": {}}) for i in range(30))
        sample = self.rows(format="ndjson", text=many, map={**DAILY_MAP, "id": "record:r-{n}"},
                           dry_run=True)["sample"]
        self.assertEqual(row_ingest.SAMPLE_NODES, len(sample))


BAD_CSV = ("sensor,predicate,value,measured_at\n"
           "s1,dry_raw,512,2026-10-25\n"
           "s1,wet_raw,wet,2026-10-25\n"
           "s2,dry_raw,500,25/10/2026\n"
           "s3,dry_raw\n"
           "s1,dry_raw,513,2026-10-25\n"
           "s4,dry_raw,499,2026-10-25\n")

BAD_MAP = {"id": "record:cal-{sensor}-{predicate}", "title": "{sensor} {predicate}", "topic": "cal",
           "props": {"value": {"column": "value", "type": "number", "required": True}},
           "valid_from": "measured_at"}

BAD_LINES = [{"line": 3, "column": "value", "reason": "not_a_number"},
             {"line": 4, "column": "measured_at", "reason": "bad_date"},
             {"line": 5, "column": "value", "reason": "missing_column"},
             {"line": 6, "column": "id", "reason": "duplicate_id"}]


class BadRows(_Store):
    def test_default_refuses_the_whole_file_and_names_each_bad_line(self):
        got = self.rows(format="csv", text=BAD_CSV, map=BAD_MAP, operation_id=str(uuid4()))
        self.assertEqual((False, "bad_rows"), (got["executed"], got["error"]))
        self.assertEqual(BAD_LINES, got["rows"]["rejected"])
        self.assertEqual((6, 0, 4), (got["rows"]["total"], got["rows"]["written"], got["rows"]["rejected_count"]))
        for nid in ("record:cal-s1-dry_raw", "record:cal-s4-dry_raw"):
            self.assertFalse(self.node(nid)["found"], nid)

    def test_skip_writes_the_good_rows_and_reports_partial(self):
        got = self.rows(format="csv", text=BAD_CSV, map=BAD_MAP, on_bad_row="skip")
        self.assertTrue(got["executed"], got)
        self.assertIs(True, got["partial"])
        self.assertEqual(BAD_LINES, got["rows"]["rejected"])
        self.assertEqual(2, got["rows"]["written"])
        first = self.node("record:cal-s1-dry_raw")["node"]
        props = first["props"] if isinstance(first["props"], dict) else json.loads(first["props"])
        self.assertEqual(512, props["value"])
        self.assertTrue(self.node("record:cal-s4-dry_raw")["found"])
        self.assertFalse(self.node("record:cal-s3-dry_raw")["found"])

    def test_a_map_error_is_refused_before_any_row(self):
        for bad in ({**BAD_MAP, "id": "concept:{sensor}"}, {**BAD_MAP, "title": ""},
                    {**BAD_MAP, "props": {"value": {"column": "value", "type": "float"}}},
                    {**BAD_MAP, "valid_from": {"column": "measured_at", "truncate": "month"}},
                    {**BAD_MAP, "colour": "x"}):
            got = self.rows(format="csv", text="not,a\n\"broken", map=bad)
            self.assertEqual("invalid_map", got["error"], bad)


class Retries(_Store):
    def test_same_file_map_and_operation_id_replays_and_a_changed_file_conflicts(self):
        op = str(uuid4())
        first = self.rows(format="csv", text=CAL_CSV, map=CAL_MAP, operation_id=op)
        self.assertTrue(first["executed"], first)
        rid = "record:cal-moisture-sensor-1-dry_raw-2026-10-25"
        rev = self.node(rid)["node"]["rev"]
        again = self.rows(format="csv", text=CAL_CSV, map=CAL_MAP, operation_id=op)
        self.assertIs(True, again["replayed"])
        self.assertEqual(first["rows"], again["rows"])
        self.assertEqual(rev, self.node(rid)["node"]["rev"])
        changed = CAL_CSV.replace("512", "508")
        conflict = self.rows(format="csv", text=changed, map=CAL_MAP, operation_id=op)
        self.assertEqual("operation_id_conflict", conflict["error"])
        self.assertEqual(rev, self.node(rid)["node"]["rev"])
        fresh = self.rows(format="csv", text=changed, map=CAL_MAP, operation_id=str(uuid4()))
        self.assertTrue(fresh["executed"], fresh)
        self.assertEqual(0, fresh["merged"]["nodes"]["created"])
        stored = self.node(rid)["node"]
        props = stored["props"] if isinstance(stored["props"], dict) else json.loads(stored["props"])
        self.assertEqual(508, props["value"])
        self.assertGreater(stored["rev"], rev)


class Caps(unittest.TestCase):
    def test_more_rows_than_the_cap_are_refused_before_conversion(self):
        text = "n\n" + "".join(f"{i}\n" for i in range(row_ingest.MAX_ROWS + 1))
        req = row_ingest.request({"format": "csv", "text": text,
                                  "map": {"id": "record:r-{n}", "title": "{n}", "topic": "t"}})
        with self.assertRaises(row_ingest.Refusal) as caught:
            row_ingest.convert(req)
        self.assertEqual(("too_many_rows", row_ingest.MAX_ROWS), (caught.exception.body["error"],
                                                                 caught.exception.body["limit"]))
        ok = "n\n" + "".join(f"{i}\n" for i in range(row_ingest.MAX_ROWS))
        done = row_ingest.convert(row_ingest.request({**req, "text": ok}))
        self.assertEqual(row_ingest.MAX_ROWS, done["rows"]["written"])

    def test_more_nodes_and_edges_than_one_write_takes_are_refused(self):
        text = "n\n" + "".join(f"{i}\n" for i in range(row_ingest.MAX_ROWS))
        links = [{"type": "relates_to", "to": f"concept:c{k}", "evidence": "e"} for k in range(4)]
        req = row_ingest.request({"format": "csv", "text": text, "map": {
            "id": "record:r-{n}", "title": "{n}", "topic": "t", "links": links}})
        with self.assertRaises(row_ingest.Refusal) as caught:
            row_ingest.convert(req)
        self.assertEqual(("too_many_rows", row_ingest.MAX_ITEMS, 25_000),
                         tuple(caught.exception.body[k] for k in ("error", "limit", "items")))

    def test_one_call_writes_at_most_20000_nodes_and_edges(self):
        self.assertEqual(20_000, row_ingest.MAX_ITEMS)

        def req(rows, extra=0):
            mapping = {"id": "record:r-{k}", "title": "{k}", "topic": "t/x",
                       "links": [{"type": "relates_to", "to": f"record:r-{{p{i}}}", "evidence": "e"} for i in range(3)]}
            if extra:
                mapping["fragment"] = {"nodes": [{"id": f"concept:x-{i}", "type": "concept", "title": "x"}
                                                 for i in range(extra)]}
            text = "k,p0,p1,p2\n" + "".join(f"{i},{(i + 1) % rows},{(i + 2) % rows},{(i + 3) % rows}\n" for i in range(rows))
            return {"map": mapping, "format": "csv", "text": text}

        out = row_ingest.convert(req(row_ingest.MAX_ROWS))
        self.assertEqual(20_000, len(out["fragment"]["nodes"]) + len(out["fragment"]["edges"]))
        with self.assertRaises(row_ingest.Refusal) as caught:
            row_ingest.convert(req(row_ingest.MAX_ROWS, extra=1))
        self.assertEqual(("too_many_rows", 20_000, 20_001),
                         tuple(caught.exception.body[k] for k in ("error", "limit", "items")))

    def test_more_text_than_one_call_takes_is_refused_before_the_map_is_read(self):
        text = "n\n" + "x" * row_ingest.MAX_TEXT_BYTES
        with self.assertRaises(row_ingest.Refusal) as caught:
            row_ingest.request({"format": "csv", "text": text, "map": {"id": "about"}})
        self.assertEqual("text_too_large", caught.exception.body["error"])

    def test_server_answers_the_named_error(self):
        from api.server import VincApp
        app = VincApp(store=SimpleNamespace())
        try:
            code, got = app.write_ingest_rows({"owner": OWNER, "format": "csv",
                                               "text": "n\n" + "x" * row_ingest.MAX_TEXT_BYTES,
                                               "map": {}, "operation_id": str(uuid4())})
        finally:
            app.jobs.shutdown()
        self.assertEqual((200, False, "text_too_large"), (code, got["executed"], got["error"]))


class Malformed(unittest.TestCase):
    MAP = {"id": "record:{k}", "title": "{k}", "topic": "x"}

    def answer(self, body):
        from api.server import VincApp
        app = VincApp(store=SimpleNamespace())
        try:
            return app.write_ingest_rows({"owner": OWNER, **body})
        finally:
            app.jobs.shutdown()

    def test_a_lone_surrogate_in_the_text_is_a_named_refusal_not_a_server_error(self):
        code, got = self.answer({"format": "csv", "text": "k\na\ud800\n", "map": self.MAP})
        self.assertEqual((200, False, "invalid_text"), (code, got["executed"], got["error"]))
        from vinc_mcp.rest_api import _failure
        self.assertEqual((400, "invalid_argument"), _failure("vinc_ingest_rows", got)[:2])
        self.assertEqual("invalid_text", _failure("vinc_ingest_rows", got)[3]["error"])

    def test_a_lone_surrogate_in_the_map_is_refused_as_an_invalid_map(self):
        for bad in ({**self.MAP, "title": "{k}\udc00"}, {**self.MAP, "props": {"\ud800": "k"}},
                    {**self.MAP, "fragment": {"nodes": [{"id": "concept:x", "title": "\ud800"}]}}):
            code, got = self.answer({"format": "csv", "text": "k\na\n", "map": bad})
            self.assertEqual((200, "invalid_map"), (code, got["error"]), bad)

    def test_an_ndjson_row_that_decodes_to_a_lone_surrogate_is_a_bad_row(self):
        text = '{"k": "a"}\n{"k": "b\\ud800"}\n'
        code, got = self.answer({"format": "ndjson", "text": text, "map": self.MAP})
        self.assertEqual((200, "bad_rows"), (code, got["error"]))
        self.assertEqual([{"line": 2, "column": "", "reason": "invalid_text"}], got["rows"]["rejected"])

    def test_a_csv_record_is_reported_by_the_line_it_starts_on(self):
        req = row_ingest.request({"format": "csv", "text": 'k,v\na,1\n"b\nmore",zz\nc,3\n', "map": {
            "id": "record:r-{_line}", "title": "{k}", "topic": "x",
            "props": {"v": {"column": "v", "type": "integer"}}}})
        got = row_ingest.convert({**req, "on_bad_row": "skip"})
        self.assertEqual([{"line": 3, "column": "v", "reason": "not_an_integer"}], got["rows"]["rejected"])
        self.assertEqual(["record:r-2", "record:r-5"], [n["id"] for n in got["fragment"]["nodes"]])
        self.assertEqual([2, 3, 5], [line for line, _row in row_ingest.parse("csv", req["text"])])


class Contract(unittest.TestCase):
    def test_the_rows_route_is_internal_because_only_the_mcp_handler_calls_it(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[2]
        contract = json.loads((root / "api" / "contract" / "sidecar.json").read_text(encoding="utf-8"))
        self.assertIs(True, contract["paths"]["/ingest/rows"]["post"]["x-internal"])
        callers = [p for p in (root / "app" / "src").rglob("*.ts*") if "/ingest/rows" in p.read_text(encoding="utf-8")]
        self.assertEqual([], callers)


class Cli(unittest.TestCase):
    def test_csv_and_map_become_one_rows_call(self):
        folder = tempfile.mkdtemp()
        data, mapping = os.path.join(folder, "cal.csv"), os.path.join(folder, "cal.map.json")
        with open(data, "w", encoding="utf-8", newline="") as out:
            out.write("﻿" + CAL_CSV.replace("\n", "\r\n"))
        with open(mapping, "w", encoding="utf-8") as out:
            json.dump(CAL_MAP, out)
        op = str(uuid4())
        args = SimpleNamespace(cmd="ingest", owner=None, file=None, csv=data, ndjson=None, map=mapping,
                               delimiter=None, skip_bad_rows=True, dry_run=True, review_claims=True,
                               operation_id=op, create_only=None)
        name, sent, destructive = tool_request(args)
        self.assertEqual(("vinc_ingest_rows", None), (name, destructive))
        self.assertEqual({"format": "csv", "text": "﻿" + CAL_CSV.replace("\n", "\r\n"), "map": CAL_MAP,
                          "on_bad_row": "skip", "dry_run": True, "review_claims": True, "operation_id": op},
                         sent)
        converted = row_ingest.convert(row_ingest.request(sent))
        self.assertEqual(2, converted["rows"]["written"])
        with self.assertRaises(ValueError):
            tool_request(SimpleNamespace(**{**vars(args), "map": None}))
        with self.assertRaises(ValueError):
            tool_request(SimpleNamespace(**{**vars(args), "csv": None, "file": mapping}))

    def test_parser_takes_one_source(self):
        from api.cli_parser import build_parser
        parser = build_parser()
        got = parser.parse_args(["ingest", "--ndjson", "d.ndjson", "--map", "m.json", "--skip-bad-rows"])
        self.assertEqual(("d.ndjson", "m.json", True), (got.ndjson, got.map, got.skip_bad_rows))
        from api.cli_parser import _UsageError
        with self.assertRaises(_UsageError):
            parser.parse_args(["ingest", "--csv", "a.csv", "--file", "f.json"])


class Surfaces(_Store):
    def test_rest_and_mcp_answer_the_same_and_share_one_receipt(self):
        from vinc_mcp.http_server import MCPHTTPApp, make_server

        def verify(key, space=None):
            return {"owner": OWNER, "scope": "full", "plan": "free"} if key == "vinc_sk_good" else None

        server = make_server(MCPHTTPApp(self.bridge, verify_key=verify), "127.0.0.1", 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}"

        def post(path, body):
            req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST",
                                         headers={"Content-Type": "application/json",
                                                  "Authorization": "Bearer vinc_sk_good"})
            try:
                response = urllib.request.urlopen(req, timeout=60)
            except urllib.error.HTTPError as exc:
                response = exc
            with response:
                return response.status, json.loads(response.read())

        try:
            op = str(uuid4())
            args = {"format": "ndjson", "text": DAILY_NDJSON, "map": DAILY_MAP, "operation_id": op}
            status, rest = post("/v1/records/rows", args)
            self.assertEqual(200, status, rest)
            self.assertTrue(rest["executed"], rest)
            rpc = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                   "params": {"name": "vinc_ingest_rows", "arguments": args}}
            status, mcp = post("/mcp", rpc)
            replay = json.loads(mcp["result"]["content"][0]["text"])
            self.assertIs(True, replay["replayed"], replay)
            self.assertEqual(rest["rows"], replay["rows"])
            self.assertEqual(rest["receipt"]["request_hash"], replay["receipt"]["request_hash"])
            status, bad = post("/v1/records/rows", {"format": "csv", "text": BAD_CSV, "map": BAD_MAP})
            self.assertEqual((400, "invalid_argument", "bad_rows"),
                             (status, bad["error"]["code"], bad["error"]["details"]["error"]))
            self.assertEqual(BAD_LINES, bad["error"]["details"]["rows"]["rejected"])
            rpc["params"]["arguments"] = {"format": "csv", "text": BAD_CSV, "map": BAD_MAP}
            status, mcp = post("/mcp", rpc)
            same = json.loads(mcp["result"]["content"][0]["text"])
            self.assertEqual(bad["error"]["details"]["rows"], same["rows"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
