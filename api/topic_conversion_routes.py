# -*- coding: utf-8 -*-
from __future__ import annotations

from store import topic_conversion_guard


def write_topic_conversion(app, body):
    from . import topic_conversion as conversion
    from store.topic_transfer import TransferRefused
    if body.get("action") == "preflight" and not topic_conversion_guard.enabled_by_env():
        return 503, {"error": "topic_conversion_unavailable"}
    source = body.get("owner")
    action = body.get("action")
    conventions_policy = body.get("conventions_policy", "retain")
    if conventions_policy not in ("retain", "move_original"):
        return 400, {"error": "invalid_conventions_policy"}
    if not isinstance(source, str) or not source.startswith("user:"):
        return 400, {"error": "personal_source_required"}
    if action not in ("preflight", "inventory-status", "stage", "status", "release", "cancel"):
        return 400, {"error": "invalid_conversion_action"}
    if action in ("preflight", "stage", "release", "cancel") and \
            app._durable is None and getattr(app, "_conversion_durable", None) is None:
        return 503, {"error": "conversion_requires_durable_ack"}
    if action in ("preflight", "inventory-status"):
        if app.store is None:
            return 503, {"error": "store_unavailable"}
        from .topic_inventory_jobs import InventoryJobs
        if not hasattr(app, "_inventory_jobs"):
            with app._inventory_jobs_lock:
                if not hasattr(app, "_inventory_jobs"):
                    app._inventory_jobs = InventoryJobs(app.jobs, app.changes.inventory_revision)
        if action == "inventory-status":
            return 200, app._inventory_jobs.status(source, body.get("ticket"))
        topic = str(body.get("topic") or "")
        def diagnose():
            conn = getattr(app.store, "_conn", None)
            try:
                if conn is not None:
                    conn.set_query_timeout(120_000)
                return conversion.preflight(app.store, source, topic, conventions_policy=conventions_policy)
            except TransferRefused as exc:
                return {"ready": False, "scope": "topic", "topic": topic, "counts_known": False,
                        "counts": None, "documents": None, "blockers": [str(exc).split(":", 1)[0]]}
            except (ValueError, KeyError, RuntimeError):
                return {"ready": False, "scope": "topic", "topic": topic, "counts_known": False,
                        "counts": None, "documents": None, "blockers": ["conversion_inventory_failed"],
                        "inventory_state": "failed"}
            finally:
                if conn is not None:
                    conn.set_query_timeout(0)
        return 200, app._inventory_jobs.start(source, topic, diagnose, policy=conventions_policy)
    if hasattr(app, "_inventory_jobs") and action in ("stage", "release", "cancel"):
        app._inventory_jobs.invalidate(source)
    def work():
        try:
            if action == "preflight":
                return conversion.preflight(app.store, source, str(body.get("topic") or ""))
            args = dict(source=source, target=body["target"], topic=body["topic"], run=body["run"])
            journal = conversion.get_journal(app.store, args["run"])
            if journal is not None:
                conversion.check_identity(journal, source=source, target=body["target"], topic=body["topic"])
                conversion.check_supported(journal)
                if not conversion.cancelled_before_stage(journal):
                    return app._resume_bounded_conversion(action, args, body.get("fingerprint"), conventions_policy)
            if action == "status" and journal is None and hasattr(app, "_conversion_jobs"):
                pending = app._conversion_jobs.status(source, args["run"])
                if pending is not None:
                    return pending
            if action == "stage" and journal is None:
                return app._resume_bounded_conversion(action, args, body.get("fingerprint"),
                                                      conventions_policy, allow_new=True)
            if action == "stage":
                out = {"status": "cancelled", "run": args["run"]}
            elif action == "release":
                raise TransferRefused("run_not_committed")
            elif action == "cancel":
                out = conversion.cancel(app.store, **args)
            else:
                out = conversion.status(app.store, **args)
            if action in ("stage", "release", "cancel"):
                for owner in (source, body["target"]):
                    app.invalidate_owner(owner)
            return out
        except (TransferRefused, ValueError, KeyError) as exc:
            return {"status": "blocked", "error": str(exc).split(":", 1)[0]}
    out = app.jobs.run_sync("topic-conversion." + action, work)
    return (409 if out.get("status") == "blocked" else 200), out


def resume_bounded_conversion(app, action, args, expected, conventions_policy="retain",
                              allow_new=False):
    from . import topic_conversion as conversion
    from .topic_conversion_jobs import ConversionJobs, StepBlocked, bounded_flow, bounded_step
    from store.topic_transfer import TransferRefused
    from . import revstamp
    durable = app._durable or app._conversion_durable
    if not hasattr(app, "_conversion_jobs"):
        app._conversion_jobs = ConversionJobs(app.jobs, work_seconds=3600)
    pending = app._conversion_jobs.status(args["source"], args["run"])
    if action == "status" and pending and pending["status"] in ("pending", "resume_required"):
        return pending
    if action in ("release", "cancel") and pending and pending["status"] == "pending":
        raise TransferRefused("conversion_resume_required")

    def invalidate():
        for owner in (args["source"], args["target"]):
            app.invalidate_owner(owner)

    if action == "stage":
        invalidate()

        def advance():
            try:
                return bounded_step(app.store, durable, **args, expected=expected,
                                    stamp=revstamp.hlc_now(app.store), qualified_indexes=True,
                                    allow_new=allow_new, conventions_policy=conventions_policy)
            except TransferRefused as exc:
                if conversion.get_journal(app.store, args["run"]) is None:
                    raise StepBlocked(str(exc).split(":", 1)[0]) from None
                raise
            finally:
                invalidate()

        journal = conversion.get_journal(app.store, args["run"])
        if journal is not None and journal["status"] in ("graph_committed", "active", "cancelled") \
                and (pending is None or pending["status"] != "pending"):
            return advance()
        return app._conversion_jobs.start(**args, expected=expected, advance=advance,
                                          conventions_policy=conventions_policy)
    flow = bounded_flow(app.store, durable, **args, qualified_indexes=True)
    if action == "release":
        result = flow.release(account_active=True)
    elif action == "cancel":
        result = flow.cancel()
    else:
        return flow.status()
    invalidate()
    app._conversion_jobs.forget(args["source"], args["run"])
    return result
