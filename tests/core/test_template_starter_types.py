from __future__ import annotations

import copy

import pytest

from api import query as q
from api import space_templates, type_contract
from tests.core.test_job_templates import OWNER as JOB_OWNER
from tests.core.test_job_templates import apply, served, space  # noqa: F401
from tests.core.test_type_contract import OWNER, lines, tconcept, write
from tests.core.test_space_shape_write import app_for, env, open_at, store  # noqa: F401


def seeds(n, **props):
    return [tconcept(f"seed{i}", starter=True, **props) for i in range(n)]


def job(**extra):
    return {**copy.deepcopy(space_templates.TEMPLATES["software"]), **extra}


class TestProblems:
    def test_twelve_starter_types_pass(self):
        assert space_templates.problems(job(types=seeds(12))) == []

    def test_thirteen_are_refused(self):
        assert any("at most 12" in p for p in space_templates.problems(job(types=seeds(13))))

    def test_a_type_not_marked_starter_is_refused(self):
        bad = [tconcept("lead")]
        assert any("starter" in p for p in space_templates.problems(job(types=bad)))

    def test_a_type_marked_ratified_is_refused(self):
        bad = seeds(1, status="ratified")
        assert any("proposed" in p for p in space_templates.problems(job(types=bad)))

    def test_a_non_type_node_is_refused(self):
        bad = [{"id": "concept:lead", "type": "concept", "title": "lead", "props": {"starter": True}}]
        assert any("concept:type" in p for p in space_templates.problems(job(types=bad)))

    def test_general_seeds_none(self):
        general = {**copy.deepcopy(space_templates.TEMPLATES[space_templates.GENERAL]), "types": seeds(1)}
        assert "general seeds no types" in space_templates.problems(general)

    @pytest.mark.parametrize("tid", list(space_templates.TEMPLATES))
    def test_every_shipped_template_passes(self, tid):
        assert space_templates.type_problems(space_templates.TEMPLATES[tid]) == []


def unconnected(res):
    return [w for w in res["warnings"] if "not connected" in w or "island" in w]


class TestNotOrphans:
    def test_the_write_does_not_flag_starter_types(self, store):
        write(store, [{"id": "concept:other", "type": "concept", "title": "Other", "props": {}}])
        res = write(store, seeds(2))
        assert unconnected(res) == [], res["warnings"]

    def test_the_write_still_flags_a_plain_concept(self, store):
        write(store, [{"id": "concept:other", "type": "concept", "title": "Other", "props": {}}])
        res = write(store, [{"id": "concept:alone", "type": "concept", "title": "Alone", "props": {}}])
        assert unconnected(res)

    def test_diagnose_leaves_starter_types_out_of_orphans(self, store):
        write(store, [*seeds(1), {"id": "concept:alone", "type": "concept", "title": "Alone", "props": {}}])
        d = q.component_diagnosis(owner=OWNER, store=store)
        if not d["executed"]:
            pytest.skip(d.get("note"))
        assert "concept:alone" in d["orphans"]
        assert type_contract.type_id("seed0") not in d["orphans"]


class TestEntityHint:
    def test_an_entity_of_a_starter_type_gets_its_own_hint(self, store):
        write(store, seeds(1))
        res = write(store, [{"id": "entity:acme", "type": "seed0", "title": "Acme"}])
        assert lines(res, "new_type") and not lines(res, "starter_type")
        assert type_contract.type_id("seed0") in type_contract.load(store, OWNER).ratified


class TestServed:
    @pytest.mark.parametrize("tid", [t for t in space_templates.TEMPLATES if t != space_templates.GENERAL])
    def test_starter_types_stay_out_of_graph_md_and_under_budget(self, space, monkeypatch, tid):  # noqa: F811
        app, _ = space
        base = len(served(app, "en").encode())
        types = [tconcept(f"zz{i}starter", starter=True) for i in range(12)]
        monkeypatch.setitem(space_templates.TEMPLATES, tid,
                            {**copy.deepcopy(space_templates.TEMPLATES[tid]), "types": types})
        res = apply(app, tid)
        assert {t["id"] for t in types} <= set(res["created"])
        text = served(app, "en")
        assert "starter" not in text
        assert len(text.encode()) <= space_templates.SERVED_BYTES
        assert len(text.encode()) - base <= space_templates.TEMPLATE_BYTES
        vocab = type_contract.load(app.store, JOB_OWNER)
        assert not any(t["id"] in vocab.ratified for t in types)
