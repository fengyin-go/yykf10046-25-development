"""Durable module records; a write transaction holds its snapshot through validation.

The store keeps one SQLite table ``modules`` where each module owns a JSON list
of records.  A single action may orchestrate several modules (for example a
sampling round touches ``sampling`` / ``annotation`` / ``voucher`` / ``audit``),
so ``edit_many`` tracks every mutated module in one ``BEGIN IMMEDIATE``
transaction and persists all of them together.
"""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3
from typing import Any

from app.seed import SEED_ROWS


class _Transaction:
    """Open write transaction plus the in-memory record lists it owns."""

    __slots__ = ("db", "records")

    def __init__(self, db: sqlite3.Connection, records: dict[str, list[dict[str, Any]]]):
        self.db = db
        self.records = records


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active: ContextVar[_Transaction | None] = ContextVar(
            "workbench_transaction", default=None
        )
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            db.executemany(
                "INSERT OR IGNORE INTO modules VALUES (?,?)",
                [
                    (name, json.dumps(rows, ensure_ascii=False))
                    for name, rows in SEED_ROWS.items()
                ],
            )

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    @contextmanager
    def edit(self, module: str):
        """Single-module write transaction (legacy skeleton entry point)."""
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            records = self.read(db, module)
            tx = _Transaction(db, {module: records})
            token = self.active.set(tx)
            try:
                yield
                db.execute(
                    "UPDATE modules SET records=? WHERE name=?",
                    (json.dumps(records, ensure_ascii=False), module),
                )
            finally:
                self.active.reset(token)

    @contextmanager
    def edit_many(self, *modules: str):
        """One atomic transaction covering several modules.

        Every module name is loaded once; handlers mutate the lists returned by
        :meth:`rows`; all lists are written back on clean exit.  If the block
        raises, the SQLite context rolls the whole transaction back.
        """
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            records = {module: self.read(db, module) for module in modules}
            tx = _Transaction(db, records)
            token = self.active.set(tx)
            try:
                yield tx
                for name, rows in records.items():
                    db.execute(
                        "UPDATE modules SET records=? WHERE name=?",
                        (json.dumps(rows, ensure_ascii=False), name),
                    )
            finally:
                self.active.reset(token)

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def module_names(self):
        return sorted(SEED_ROWS)

    def rows(self, module: str) -> list[dict[str, Any]]:
        tx = self.active.get()
        if tx is not None:
            if module in tx.records:
                return tx.records[module]
            # Cross-module read inside an open transaction sees its snapshot.
            return self.read(tx.db, module)
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module: str, entry_id: int) -> dict[str, Any] | None:
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            for key, encoded in db.execute(
                "SELECT name, records FROM modules ORDER BY name"
            ):
                rows = json.loads(encoded)
                modules.append(
                    dict(
                        name=key,
                        created=len(rows),
                        pending=sum(bool(r.get("pending")) for r in rows),
                        abnormal=sum(bool(r.get("abnormal")) for r in rows),
                    )
                )
        cards = [{"label": "业务模块", "value": len(modules)}]
        for field, label in [
            ("created", "记录总数"),
            ("pending", "待处理"),
            ("abnormal", "异常量"),
        ]:
            cards.append({"label": label, "value": sum(row[field] for row in modules)})
        return {"cards": cards, "modules": modules}


store = Store()
