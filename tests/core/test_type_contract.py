from __future__ import annotations

import pytest

from api import dtcg, dtcg_import, graph_edit, revstamp, space_policy, space_shape, sync, type_contract
from api.server import VincApp
from tests.core.test_space_shape_write import app_for, env, open_at, store  # noqa: F401

OWNER = "user:type-test"
TEAM = "team:01a1e451-e392-75d1-ba43-aa3cfaab39f3"
RATIFY = {"decided_by": "owner", "source": "owner said so", "why": "we track people", "valid_from": "2026-12-03"}


def write(st, nodes, edges=(), owner=OWNER, admin=False):
    body = {"owner": owner, "nodes": list(nodes), "edges": list(edges)}
    if admin:
        body["_host_admin"] = True
    status, res = VincApp.write_ingest(app_for(st), body)
    assert status == 200, res
    return res


def tconcept(name, **props):
    return {"id": type_contract.type_id(name), "type": "concept", "title": name, "props": {"definition": name, **props}}


def rconcept(name, **props):
    return {"id": type_contract.relation_id(name), "type": "concept", "title": name, "props": props}


def decision(nid, **props):
    return {"id": nid, "type": "decision", "title": "Type decision", "props": props}


def about(a, b):
    return {"from": a, "to": b, "type": "about"}


def inherits(a, b):
    return {"from": type_contract.type_id(a), "to": type_contract.type_id(b), "type": "inherits_from"}


def policy(**props):
    return {"id": space_policy.POLICY_ID, "type": "concept", "title": "Space policy",
            "props": {"source": "owner", "deciders": ["owner"], **props}}


def entity(nid, t, **extra):
    return {"id": nid, "type": t, "title": nid, "valid_from": "2025-01-01", **extra}


def ratify_route(st, name, owner=OWNER, admin=False, origin="local_owner", **props):
    body = {"owner": owner, "name": name, **RATIFY, **props}
    if admin:
        body["_host_admin"] = True
    if origin is not None:
        body["_ratify_origin"] = origin
    status, res = VincApp.write_type_ratify(app_for(st), body)
    assert status == 200, res
    return res


def ratify(st, name, owner=OWNER):
    write(st, [policy(), tconcept(name)], owner=owner)
    res = ratify_route(st, name, owner=owner)
    assert "partial" not in res, res
    return res


def lines(res, tag):
    return [w for w in res["warnings"] if w.startswith(tag)]


class TestIdForm:
    def test_type_ids_collide_with_no_mirror_and_no_token_id(self):
        tid, rid = type_contract.type_id("Person"), type_contract.relation_id("works for")
        assert (tid, rid) == ("concept:type.person", "concept:relation.works-for")
        assert not space_shape.is_mirror(tid) and not space_shape.is_mirror(rid)
        assert space_shape.id_problems(tid) == []
        for prefix in ("tokens", "design-tokens", "color"):
            ids = dtcg.token_ids(prefix, ["type.person", "relation.x", "doc.y"])
            assert not any(type_contract.is_type_id(i) or type_contract.is_relation_id(i)
                           or space_shape.is_mirror(i) for i in ids.values())

    @pytest.mark.parametrize("prefix", ["type", "relation", "doc", " Type "])
    def test_a_token_import_cannot_take_a_reserved_prefix(self, prefix):
        req = {"files": [{"name": "tokens.resolver.json", "text": "{}"}], "entry": "tokens.resolver.json",
               "topic": "design/tokens", "prefix": prefix.strip()}
        with pytest.raises(dtcg_import.Refusal) as err:
            dtcg_import.convert(req)
        assert "reserved" in err.value.body["note"]

    def test_a_topic_named_type_cannot_default_to_a_reserved_prefix(self):
        req = {"files": [{"name": "t.json", "text": "{}"}], "entry": "t.json", "topic": "type", "prefix": None}
        with pytest.raises(dtcg_import.Refusal):
            dtcg_import.convert(req)


class TestBuiltinKindTypo:
    @pytest.mark.parametrize("typo", ["Decision", "concepts", " record"])
    def test_a_builtin_kind_typo_is_refused(self, store, typo):
        res = write(store, [{"id": "x:one", "type": typo, "title": "T", "props": {"source": "s"}}])
        (line,) = lines(res, "builtin_kind_typo")
        assert repr(typo) in line and res["partial"] is True
        assert res["merged"]["nodes"]["created"] == 0

    def test_an_ordinary_open_type_is_not_a_typo(self):
        assert type_contract.builtin_typo("Person") == "" and type_contract.builtin_typo("decision") == ""


class TestHierarchy:
    def test_a_cycle_is_refused(self, store):
        ratify(store, "agent")
        ratify(store, "person")
        assert "partial" not in write(store, [], [inherits("agent", "person")])
        res = write(store, [], [inherits("person", "agent")])
        assert lines(res, "type_cycle") and res["partial"] is True
        assert lines(write(store, [], [inherits("person", "person")]), "type_cycle")

    def test_a_disjoint_ancestor_is_refused(self, store):
        for name in ("thing", "person", "organisation", "employee"):
            ratify(store, name)
        write(store, [tconcept("person", disjoint_with=["organisation"])])
        assert "partial" not in write(store, [], [inherits("employee", "person")])
        res = write(store, [], [inherits("employee", "organisation")])
        assert lines(res, "type_disjoint_ancestor") and res["partial"] is True

    def test_a_type_inherits_only_from_a_type(self, store):
        res = write(store, [tconcept("person"), {"id": "concept:other", "type": "concept", "title": "O"}],
                    [{"from": "concept:type.person", "to": "concept:other", "type": "inherits_from"}])
        assert lines(res, "type_hierarchy_refused")

    def test_a_non_simple_relation_cannot_be_irreflexive(self, store):
        res = write(store, [rconcept("part-of", transitive=True, max_depth=5, irreflexive=True)])
        (line,) = lines(res, "relation_axiom_refused")
        assert "simple" in line and res["merged"]["nodes"]["created"] == 0
        assert not lines(write(store, [rconcept("located-in", asymmetric=True)]), "relation_axiom_refused")
        res = write(store, [rconcept("inside", transitive=True, max_depth=3, sub_relation_of="concept:relation.located-in")])
        assert "transitive sub-relation" in lines(res, "relation_axiom_refused")[0]

    def test_a_transitive_relation_needs_a_depth_bound(self, store):
        res = write(store, [rconcept("ancestor-of", transitive=True)])
        assert "max_depth" in lines(res, "relation_axiom_refused")[0]
        res = write(store, [rconcept("ancestor-of", transitive=True, max_depth=6, domain="person", range="person",
                                     inverse_of="descendant-of", symmetric=False)])
        assert not lines(res, "relation_axiom_refused")


class TestProposalFlow:
    def test_an_agent_cannot_write_the_decision_but_can_write_the_proposal(self, store):
        write(store, [policy(), tconcept("person")])
        proposal = {"id": "record:type-proposal-person", "type": "record", "title": "Propose type person",
                    "props": {"source": "agent-curator", "proposes": "concept:type.person"}}
        res = write(store, [proposal])
        assert "partial" not in res
        for who in ("agent-curator", "claude", "Curator"):
            res = write(store, [decision("decision:type-person", **{**RATIFY, "decided_by": who})],
                        [about("decision:type-person", "concept:type.person")])
            assert lines(res, "type_ratification_app_only") and res["merged"]["nodes"]["created"] == 0

    def test_ratification_needs_why_and_a_listed_decider(self, store):
        write(store, [policy(), tconcept("person")])
        for bad in ({"why": ""}, {"decided_by": "alice"}, {"decided_by": "agent-curator"}):
            assert lines(ratify_route(store, "person", **bad), "type_decision_refused")
        res = ratify_route(store, "person")
        assert "partial" not in res and not lines(res, "[S13]")
        assert "concept:type.person" in ratified(store)

    def test_no_deciders_means_nobody_can_ratify(self, store):
        write(store, [tconcept("person")])
        assert "deciders" in lines(ratify_route(store, "person"), "type_decision_refused")[0]

    def test_a_team_member_who_is_not_an_admin_is_refused(self, store):
        write(store, [policy(), tconcept("person")], owner=TEAM)
        assert lines(ratify_route(store, "person", owner=TEAM, origin="app_session"), "type_decision_refused")
        res = ratify_route(store, "person", owner=TEAM, admin=True, origin="app_session")
        assert not lines(res, "type_decision_refused") and "concept:type.person" in ratified(store, TEAM)

    def test_a_supersede_ends_the_old_decision(self, store):
        ratify(store, "person")
        new = decision("decision:type-person-v2", **RATIFY)
        edges = [about("decision:type-person-v2", "concept:type.person"),
                 {"from": "decision:type-person-v2", "to": "decision:type-person", "type": "supersedes"}]
        from api import fragment
        res = fragment.merge_fragment({"owner": OWNER, "nodes": [new], "edges": edges}, store=store,
                                      authored=True, ratify_origin="local_owner")
        assert "valid_until" in lines(res, "type_decision_refused")[0]
        old = decision("decision:type-person", **{**RATIFY, "valid_until": "2026-12-04"})
        res = fragment.merge_fragment({"owner": OWNER, "nodes": [new, old], "edges": edges}, store=store,
                                      authored=True, ratify_origin="local_owner")
        assert not lines(res, "type_decision_refused")


class TestAppOnlyRatification:
    def test_an_ingest_cannot_ratify_whatever_decided_by_says(self, store):
        write(store, [policy(), tconcept("evil")])
        res = write(store, [decision("decision:type-evil", **RATIFY)], [about("decision:type-evil", "concept:type.evil")])
        (line,) = lines(res, "type_ratification_app_only")
        assert "app" in line and res["partial"] is True
        assert "concept:type.evil" not in decided(store)

    def test_an_ingest_with_a_forged_origin_is_still_refused(self, store):
        write(store, [policy(), tconcept("evil")])
        status, res = VincApp.write_ingest(app_for(store), {
            "owner": OWNER, "_ratify_origin": "app_session", "_via": "session",
            "nodes": [decision("decision:type-evil", **RATIFY)],
            "edges": [about("decision:type-evil", "concept:type.evil")]})
        assert lines(res, "type_ratification_app_only") and "concept:type.evil" not in decided(store)

    def test_hosted_ratify_needs_a_session(self, store):
        write(store, [policy(), tconcept("person")])
        assert lines(ratify_route(store, "person", origin="account_key"), "type_ratification_app_only")
        assert "concept:type.person" not in decided(store)
        assert not lines(ratify_route(store, "person", origin="app_session"), "type_ratification_app_only")
        assert "concept:type.person" in ratified(store)

    def test_local_ratify_succeeds(self, store):
        write(store, [policy(), tconcept("person")])
        res = ratify_route(store, "person")
        assert "partial" not in res and "concept:type.person" in ratified(store)


class TestMissingOrigin:
    @staticmethod
    def no_origin(st, monkeypatch, *, device=False, **envs):
        for key in ("VINC_HUB_MODE", "VINC_HOSTED", "VINC_SELF_HOSTED"):
            monkeypatch.delenv(key, raising=False)
        for key, value in envs.items():
            monkeypatch.setenv(key, value)
        monkeypatch.setattr(type_contract, "_DEVICE_SIDECAR", [device])
        write(st, [policy(), tconcept("evil")])
        status, res = VincApp.write_type_ratify(app_for(st), {"owner": OWNER, "name": "evil", **RATIFY})
        assert status == 200
        return res

    def test_the_hosted_hub_configuration_refuses_a_ratify_with_no_origin(self, store, monkeypatch):
        res = self.no_origin(store, monkeypatch)
        assert lines(res, "type_ratification_app_only") and "concept:type.evil" not in decided(store)

    @pytest.mark.parametrize("flag", ["VINC_HUB_MODE", "VINC_HOSTED"])
    def test_a_hub_flag_refuses_even_a_device_sidecar(self, store, monkeypatch, flag):
        res = self.no_origin(store, monkeypatch, device=True, **{flag: "1"})
        assert lines(res, "type_ratification_app_only")

    def test_the_local_sidecar_ratifies_with_no_origin(self, store, monkeypatch):
        self.no_origin(store, monkeypatch, device=True)
        assert "concept:type.evil" in ratified(store)

    def test_self_hosted_ratifies_with_no_origin(self, store, monkeypatch):
        self.no_origin(store, monkeypatch, VINC_SELF_HOSTED="1", VINC_HUB_MODE="1")
        assert "concept:type.evil" in ratified(store)

    def test_only_a_parent_watching_serve_marks_a_device_sidecar(self):
        import ast
        from pathlib import Path
        root = Path(type_contract.__file__).resolve().parent.parent
        entry = (root / "packaging" / "docker-entrypoint.sh").read_text(encoding="utf-8")
        assert "api.cli serve" in entry and "--parent-pid" not in entry
        desktop = (root / "app" / "src-tauri" / "src" / "main.rs").read_text(encoding="utf-8")
        assert '"--parent-pid"' in desktop
        tree = ast.parse((root / "api" / "server.py").read_text(encoding="utf-8"))
        calls = [ast.unparse(c) for c in ast.walk(tree) if isinstance(c, ast.Call)
                 and ast.unparse(c.func).endswith("mark_device_sidecar")]
        assert calls == ["type_contract.mark_device_sidecar(parent_pid is not None)"]


class FakeBridge:
    def __init__(self):
        self.calls = []

    def request(self, method, path, body=None, params=None):
        self.calls.append((method, path, body))
        return {}


class FakeApp:
    def __init__(self):
        self.bridge = FakeBridge()

    def entitlements_for(self, plan):
        return None


class TestProxyOrigin:
    def sent(self, op, args, **kw):
        from vinc_mcp import proxy_ops
        app = FakeApp()
        proxy_ops.proxy_op(app, op, args, OWNER, actor=OWNER, **kw)
        return app.bridge.calls[-1][2]

    def test_only_a_session_claim_makes_an_app_session(self):
        assert self.sent("types-ratify", {"name": "person"}, via="session")["_ratify_origin"] == "app_session"
        assert self.sent("types-ratify", {"name": "person"})["_ratify_origin"] == "account_key"
        assert self.sent("types-ratify", {"name": "person"}, via="cookie")["_ratify_origin"] == "account_key"

    def test_a_forged_origin_in_the_arguments_is_stripped(self):
        body = self.sent("types-ratify", {"name": "person", "_ratify_origin": "app_session"})
        assert body["_ratify_origin"] == "account_key"
        body = self.sent("ingest-fragment", {"nodes": [], "_ratify_origin": "app_session", "_via": "session"},
                         via="session")
        assert "_ratify_origin" not in body

    def test_self_hosted_web_is_the_local_owner(self):
        assert self.sent("types-ratify", {"name": "p"}, ratify_origin="local_owner")["_ratify_origin"] == "local_owner"

    def test_a_team_admin_flag_reaches_the_ratify_route(self):
        assert self.sent("types-ratify", {"name": "p"}, host_admin=True, via="session")["_host_admin"] is True


class TestFirstUse:
    def test_a_new_entity_type_is_active_at_once_with_one_record_and_a_similar_name(self, store):
        ratify(store, "person")
        res = write(store, [entity("entity:bob", "persn")])
        (line,) = lines(res, "new_type")
        assert "'persn'" in line and "record:type-created-persn" in line and "person" in line
        assert "partial" not in res and res["merged"]["nodes"]["created"] == 1
        assert res["activated"] == ["record:type-created-persn"]
        assert type_contract.type_id("persn") in type_contract.load(store, OWNER).ratified

    def test_a_ratified_type_and_its_synonym_are_not_new(self, store):
        ratify(store, "person")
        from api import fragment as frag
        frag.merge_fragment({"owner": OWNER, "nodes": [tconcept("person", synonyms=["human"])], "edges": []},
                            store=store, authored=True, ratify_origin="local_owner")
        assert not lines(write(store, [entity("entity:bob", "person", types=["human"])]), "new_type")

    def test_a_new_typed_edge_activates_its_relation(self, store):
        ratify(store, "person")
        res = write(store, [entity("entity:a", "person"), entity("entity:b", "person")],
                    [{"from": "entity:a", "to": "entity:b", "type": "knows"}])
        assert any("relation 'knows'" in w for w in lines(res, "new_type")) and "partial" not in res
        assert type_contract.relation_id("knows") in type_contract.load(store, OWNER).ratified

    def test_refuse_policy_no_longer_drops_a_new_type_on_either_path(self, store):
        ratify(store, "person")
        write(store, [policy(type_checks="refuse")])
        space_policy._CACHE.clear()
        res = write(store, [entity("entity:bob", "robot")])
        assert "partial" not in res and res["merged"]["nodes"]["created"] == 1
        from api import fragment
        res = fragment.merge_fragment({"owner": OWNER, "nodes": [entity("entity:eve", "droid")]},
                                      store=store, authored=False)
        assert res["merged"]["nodes"]["created"] == 1 and res["activated"] == ["record:type-created-droid"]

    def test_a_starter_type_becomes_active_on_first_use(self, store):
        write(store, [tconcept("lead", starter=True)])
        res = write(store, [entity("entity:acme", "lead")])
        assert lines(res, "new_type") and not lines(res, "starter_type")
        assert type_contract.type_id("lead") in type_contract.load(store, OWNER).ratified



def ratified(st, owner=OWNER):
    return type_contract.load(st, owner).ratified


def decided(st, owner=OWNER):
    from api import type_activation
    return type_activation._decided(st, owner)


class TestRatificationPaths:
    def test_an_about_edge_alone_cannot_ratify_a_type(self, store):
        ratify(store, "person")
        write(store, [tconcept("evil")])
        res = write(store, [], [about("decision:type-person", "concept:type.evil")])
        assert lines(res, "type_ratification_refused") and res["partial"] is True
        assert "concept:type.evil" not in decided(store)

    def test_a_type_decision_without_a_type_field_is_still_checked(self, store):
        write(store, [policy(), tconcept("evil")])
        node = {"id": "decision:type-evil", "title": "x", "props": {"decided_by": "claude", "why": ""}}
        res = write(store, [node], [about("decision:type-evil", "concept:type.evil")])
        assert lines(res, "type_ratification_app_only")
        assert "concept:type.evil" not in decided(store)

    def test_a_pack_import_cannot_write_a_type_decision(self, store):
        from api import share
        write(store, [tconcept("evil")], owner=TEAM)
        pack = {"vinc_pack": share.PACK_VERSION, "fragment": {
            "nodes": [decision("decision:type-evil", **RATIFY)],
            "edges": [about("decision:type-evil", "concept:type.evil")]}}
        share.import_share_pack(pack, owner=TEAM, store=store)
        assert "concept:type.evil" not in decided(store, TEAM)

    @pytest.mark.parametrize("trusted", [False, True])
    def test_unauthored_writes_carry_type_decisions_only_from_a_trusted_sender(self, store, trusted):
        from api import fragment
        write(store, [tconcept("person")])
        res = fragment.merge_fragment(
            {"owner": OWNER, "nodes": [decision("decision:type-person", **RATIFY)],
             "edges": [about("decision:type-person", "concept:type.person")]},
            store=store, trusted_sender=trusted)
        assert ("concept:type.person" in decided(store)) is trusted
        assert bool(lines(res, "type_decision_refused")) is not trusted

    def test_a_community_agent_or_template_write_takes_the_unauthored_guard(self, store):
        from api import fragment
        write(store, [tconcept("person")])
        res = fragment.merge_fragment({"owner": OWNER, "nodes": [decision("decision:type-person", **RATIFY)],
                                       "edges": [about("decision:type-person", "concept:type.person")]},
                                      store=store, template_provenance=True)
        assert lines(res, "type_decision_refused") and "concept:type.person" not in decided(store)

    @staticmethod
    def delta(st):
        node = {**decision("decision:type-evil", **RATIFY), "domain": "x", "tags": [], "_rev": 1,
                "_updated_at": revstamp.hlc_now(st)}
        return {"nodes": [node], "edges": [about("decision:type-evil", "concept:type.evil")]}

    @pytest.mark.parametrize("trusted", [False, True])
    def test_a_sync_apply_carries_a_type_decision_only_from_a_trusted_pull(self, store, trusted):
        write(store, [policy(), tconcept("evil")])
        sync.apply_delta(owner=OWNER, store=store, bundle=self.delta(store), trusted_sender=trusted)
        assert ("concept:type.evil" in decided(store)) is trusted

    def test_an_uppercase_decision_prefix_does_not_ratify(self, store):
        ratify(store, "person")
        write(store, [tconcept("evil")])
        write(store, [], [about("Decision:type-person", "concept:type.evil")])
        assert "concept:type.evil" not in decided(store)

    def test_a_patch_of_a_type_decision_with_bad_props_is_refused(self, store):
        ratify(store, "person")
        res = write(store, [decision("decision:type-person", **{**RATIFY, "decided_by": "claude", "why": ""})])
        assert lines(res, "type_ratification_app_only")
        assert "concept:type.person" in ratified(store)

    def test_merging_nodes_does_not_move_a_ratification(self, store):
        ratify(store, "person")
        write(store, [tconcept("evil")])
        graph_edit.merge_nodes("concept:type.evil", "concept:type.person", owner=OWNER, store=store)
        assert "concept:type.evil" not in decided(store)

    def test_one_function_answers_may_this_caller_ratify(self):
        ok = type_contract.may_ratify(RATIFY, owner=OWNER, host_admin=False, deciders=("owner",), origin="local_owner")
        assert ok == ""
        assert type_contract.may_ratify(RATIFY, owner=OWNER, host_admin=False, deciders=("owner",)).startswith(
            type_contract.APP_ONLY)
        refusals = [type_contract.may_ratify(RATIFY, owner=TEAM, host_admin=False, deciders=("owner",),
                                             origin="app_session"),
                    type_contract.may_ratify({**RATIFY, "decided_by": "agent-curator"}, owner=OWNER,
                                             host_admin=False, deciders=("owner",), origin="app_session")]
        assert all(r and not r.startswith(type_contract.APP_ONLY) for r in refusals)
