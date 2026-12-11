import platform
import threading

from app import deltas, feedback, inventory, journal, observability, orders as order_store, policies, release_checks, releases
from app.access import Actor
from app.db import Store
from app.domain.contracts import COMMANDS, DEMOS, OTHER_POLICY, POLICY, PROFILE, RECORDS
from app.domain import orders as order_domain
from app.errors import BusinessError
from app.jsoncodec import integer, object_value, text
from app.mutations import operate
from app.search import context_for, live_search


class CatalogService:
    def __init__(self, database):
        self.store = Store(database)
        self.store.initialize()
        # Published snapshots are immutable per generation.  The order-opening
        # wave reads the same 1000-material catalog 48 times; caching the
        # checksum-verified record list keeps each opening far under the
        # 80 ms p95 budget.  A new publication changes the active generation
        # and transparently rebuilds the cache.
        self._catalog_cache = None
        self._catalog_lock = threading.Lock()
        self.order_committer = order_store.OrderCommitter(self.store)

    def seed(self):
        with self.store.transaction(write=True) as db:
            current = releases.active(db)
            if current is not None:
                return {"created": False, **current}
            inventory.ingest(db, [{"id": row["id"], "sequence": 1, "record": row} for row in RECORDS])
            revision = policies.stage(db, POLICY, "seed")["revision"]
            alternate = policies.stage(db, OTHER_POLICY, "seed")["revision"]
            release = releases.publish(db, revision, 0, "seed", "seed")
            journal.append(db, "seed", "seed", release["generation"], {"alternate_revision": alternate})
            return {"created": True, **release}

    def profile(self):
        return {**PROFILE, "operations": COMMANDS, "sample_queries": [item[0] for item in DEMOS]}

    def status(self):
        mode = self.store.check()
        with self.store.transaction() as db:
            release = releases.active(db)
        return {"status": "ok", "python": platform.python_version(), "journal_mode": mode, "generation": release["generation"] if release else 0}

    def info(self, actor):
        actor.require("preview")
        with self.store.transaction() as db:
            return {"current": releases.active(db), "policies": policies.inventory(db),
                    "releases": releases.all_releases(db), "input_high_water": inventory.change_number(db)}

    def search(self, actor, query, observe=False):
        actor.require("search")
        if type(observe) is not bool:
            raise BusinessError("observe must be boolean")
        with self.store.transaction(write=observe) as db:
            result = live_search(db, query, actor)
            if observe:
                result["impression_id"] = feedback.expose(db, actor.name, result["generation"], result)
            return result

    def preview(self, actor, payload):
        actor.require("preview")
        with self.store.transaction() as db:
            return release_checks.preview(db, actor, payload)

    def deltas(self, actor, after=0, ceiling=None, limit=25):
        actor.require("preview")
        with self.store.transaction() as db:
            return deltas.changes_page(db, after, ceiling, limit)

    def events(self, actor, after=0):
        actor.require("audit")
        with self.store.transaction() as db:
            return journal.recent(db, after)

    def measurements(self, actor, generation):
        actor.require("audit")
        with self.store.transaction() as db:
            return observability.measurements(db, generation)

    def add_feedback(self, actor, payload):
        actor.require("feedback")
        with self.store.transaction(write=True) as db:
            return feedback.record(db, actor.name, payload)

    # -- 备件单（spare-parts orders）---------------------------------------
    def _published_catalog(self, db):
        current = releases.active(db)
        if current is None:
            raise BusinessError("Publish a catalog before opening orders")
        cached = self._catalog_cache
        if cached is not None and cached["generation"] == current["generation"]:
            return current, cached["records"], cached["policy"], cached.get("prepared")
        # Single-flight the cold build: four counters start together and would
        # otherwise each verify/checksum the 1000-document snapshot at once.
        with self._catalog_lock:
            cached = self._catalog_cache
            if cached is not None and cached["generation"] == current["generation"]:
                return current, cached["records"], cached["policy"], cached.get("prepared")
            rows = releases.checked_snapshot(db, current)
            records = [body for _, _, body in rows]
            policy = policies.get(db, current["revision"])
            from app.domain.citations import prepare_index
            prepared = prepare_index(records, policy.get("synonyms", {}))
            self._catalog_cache = {"generation": current["generation"],
                                  "checksum": current["checksum"],
                                  "records": records, "policy": policy,
                                  "prepared": prepared}
            return current, records, policy, prepared

    def create_order(self, actor, payload):
        """Open one spare-parts order citing exactly one approved passage."""
        actor.require("orders")
        payload = object_value(payload, "order request")
        # Read the published, checksum-verified snapshot in a short read
        # transaction so the 4-counter x 12-order opening wave never serializes
        # on catalog verification.  The insert below is a tiny write tx.
        with self.store.transaction() as db:
            current, records, policy, prepared = self._published_catalog(db)
            query = payload.get("query") if isinstance(payload.get("query"), dict) else payload
            context = context_for(actor, current, query)
            counter = payload.get("counter")
            if isinstance(counter, str) and counter.strip():
                context["counter"] = counter.strip()[:80]
            try:
                order = order_domain.issue_order(payload, records, policy, context,
                                                 prepared=prepared)
            except (ValueError, TypeError, KeyError, OverflowError) as error:
                raise BusinessError(str(error)[:300]) from error
            generation = current["generation"]
        self.order_committer.record(order, actor.name, generation)
        return order

    # Friendly aliases for the counter vocabulary used across entry points.
    open_order = create_order
    issue_order = create_order
    place_order = create_order
    create_spare_order = create_order
    open_spare_order = create_order

    def get_order(self, actor, order_id):
        actor.require("orders")
        order_id = text(order_id, "order_id", 96)
        with self.store.transaction() as db:
            return order_store.fetch(db, order_id)

    def list_orders(self, actor, limit=50):
        actor.require("orders")
        with self.store.transaction() as db:
            if "audit" in actor.role and actor.role == "publisher":
                return {"orders": order_store.list_orders(db, actor=None, limit=limit)}
            return {"orders": order_store.list_orders(db, actor=actor.name, limit=limit)}

    def recheck_order(self, actor, order_id):
        """Re-verify the frozen citation of an existing order after errata."""
        actor.require("orders")
        order_id = text(order_id, "order_id", 96)
        with self.store.transaction(write=True) as db:
            order = order_store.fetch(db, order_id)
            current, records, policy, _prepared = self._published_catalog(db)
            context = {"actor": actor.name, "role": actor.role,
                       "revision": current["revision"], "generation": current["generation"]}
            try:
                verdict = order_domain.recheck_order(order, records, policy, context)
            except (ValueError, TypeError, KeyError, OverflowError) as error:
                raise BusinessError(str(error)[:300]) from error
            journal.append(db, actor.name, "recheck_spare_order", current["generation"],
                           {"order_id": order_id, "status": verdict["status"],
                            "reason": verdict.get("reason")})
            return verdict

    def edit(self, actor, action, body, key):
        actor.require("publish" if action in {"publish", "rollback"} else
                      "workflow" if action == "operate" else "edit")
        body = object_value(body)
        with self.store.transaction(write=True) as db:
            def apply():
                if action == "ingest":
                    output = inventory.ingest(db, body.get("events"))
                elif action == "stage":
                    output = policies.stage(db, body.get("policy"), actor.name)
                elif action == "publish":
                    output = release_checks.publish(db, actor, body)
                elif action == "rollback":
                    current = releases.require_generation(db, body.get("expected_generation"))
                    if current is None:
                        raise BusinessError("No publication to roll back")
                    output = releases.publish(db, current["revision"], current["generation"], actor.name,
                                              "rollback", integer(body.get("target_generation"), "target_generation", 1))
                elif action == "operate":
                    output = operate(db, actor, body.get("command"), body.get("payload", {}),
                                     body.get("expected_generation"))
                else:
                    raise BusinessError("Unknown change operation")
                current = releases.active(db)
                journal.append(db, actor.name, action, current["generation"] if current else None,
                               {"result": {name: item for name, item in output.items() if name != "response"}})
                return output
            return journal.once(db, actor.name, key, action, body, apply)

    def demo(self):
        self.seed()
        actor = Actor("demo-viewer", "viewer")
        examples = []
        for query, expected in DEMOS:
            result = self.search(actor, query)
            actual = result["items"][0]["id"] if result["items"] else None
            examples.append({"query": query, "expected": expected, "actual": actual,
                             "pass": actual == expected, "generation": result["generation"]})
        return {"project": PROFILE["title"], "examples": examples,
                "passed": sum(example["pass"] for example in examples)}
