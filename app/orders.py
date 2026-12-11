"""Persistent spare-parts order records and their audit trail helpers."""

import sqlite3
import threading

from app import journal
from app.jsoncodec import dump, load
from app.errors import Missing


def save(db, order):
    db.execute(
        "INSERT INTO spare_orders(order_id,actor,counter,generation,body) VALUES (?,?,?,?,?)",
        (order["order_id"], order.get("actor", ""), order.get("counter", ""),
         order.get("generation"), dump(order)),
    )
    return order


def fetch_row(db, order_id):
    return db.execute("SELECT * FROM spare_orders WHERE order_id=?", (order_id,)).fetchone()


def fetch(db, order_id):
    row = fetch_row(db, order_id)
    if row is None:
        raise Missing("Spare order does not exist")
    order = load(row["body"])
    order.setdefault("order_id", row["order_id"])
    order["_record"] = {"actor": row["actor"], "counter": row["counter"],
                        "generation": row["generation"], "created": row["created"]}
    return order


def list_orders(db, actor=None, limit=50):
    limit = max(1, min(int(limit), 200))
    if actor is None:
        rows = db.execute(
            "SELECT body, created FROM spare_orders ORDER BY rowid DESC LIMIT ?", (limit,))
    else:
        rows = db.execute(
            "SELECT body, created FROM spare_orders WHERE actor=? ORDER BY rowid DESC LIMIT ?",
            (actor, limit))
    result = []
    for row in rows:
        order = load(row["body"])
        order["created"] = row["created"]
        result.append(order)
    return result


def count(db):
    return db.execute("SELECT COUNT(*) FROM spare_orders").fetchone()[0]


class OrderCommitter:
    """Thread-local SQLite writer for the high-frequency order-opening path.

    Each counter thread reuses one connection and one short
    ``BEGIN IMMEDIATE`` transaction per order (order row plus audit event),
    avoiding connection setup and reducing write-lock churn in the
    four-counter wave.  SQLite still serializes writers; the transactions are
    only two tiny inserts under WAL + synchronous=NORMAL.
    """

    def __init__(self, store):
        self.store = store
        self._local = threading.local()

    def _connection(self):
        db = getattr(self._local, "db", None)
        if db is None:
            db = self.store.connect()
            self._local.db = db
        return db

    def _reset(self):
        db = getattr(self._local, "db", None)
        if db is not None:
            try:
                db.close()
            except sqlite3.Error:
                pass
        self._local.db = None

    def record(self, order, actor, generation):
        details = {"order_id": order["order_id"], "source_id": order["source"]["id"],
                   "packet": order["source"]["packet"], "clause": order["source"]["clause"],
                   "revision": order["source"]["revision"], "dimension_mm": order["dimension_mm"],
                   "attachment": order["attachment"]["kind"]}
        for attempt in (1, 2):
            db = self._connection()
            try:
                db.execute("BEGIN IMMEDIATE")
                save(db, order)
                journal.append(db, actor, "open_spare_order", generation, details)
                db.commit()
                return order
            except BaseException:
                try:
                    db.rollback()
                except sqlite3.Error:
                    pass
                self._reset()
                if attempt == 2:
                    raise
                # A fresh connection on the retry; busy_timeout already waited.
