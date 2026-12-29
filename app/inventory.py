"""Validated POS updates. A request reads a single, consistent menu snapshot."""

from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache, wraps

from pydantic import BaseModel, ConfigDict, Field

from .db import db


class Item(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    id: str = Field(pattern=r"^MK\d{3,6}$")
    available: bool
    price: int = Field(ge=1, le=1_000_000)


class Inventory(Mapping):
    def __init__(self, base):
        self.base = base
        self.snapshot = lru_cache(maxsize=4)(self._snapshot)
        self.revision = ContextVar("catalog", default=())

    def _snapshot(self, revision):
        if not revision:
            return self.base
        data = self.base.copy()
        for code, price, active in revision:
            if not active:
                data.pop(code, None)
            elif code in data:
                data[code] = data[code].model_copy(update={"price_kzt": price})
        return data

    def __getitem__(self, key):
        return self.snapshot(self.revision.get())[key]

    def __iter__(self):
        return iter(self.snapshot(self.revision.get()))

    def __len__(self):
        return len(self.snapshot(self.revision.get()))

    def values(self):
        return self.snapshot(self.revision.get()).values()

    @contextmanager
    def using(self, c):
        # Identity is independent of database path, avoids stale cached searches.
        revision = tuple(
            tuple(r)
            for r in c.execute("SELECT id,price,active FROM inventory ORDER BY id")
        )
        token = self.revision.set(revision)
        try:
            yield
        finally:
            self.revision.reset(token)

    def scope(self, fn):
        @wraps(fn)
        def current(*args, **kwargs):
            with db() as c, self.using(c):
                return fn(*args, **kwargs)

        return current

    def apply(self, items):
        if len(set(i.id for i in items)) != len(items) or any(
            i.id not in self.base for i in items
        ):
            raise ValueError("unknown or duplicate menu id")
        with db(True) as c:
            c.executemany(
                "INSERT OR REPLACE INTO inventory(id,price,active) VALUES(?,?,?)",
                [(i.id, i.price, i.available) for i in items],
            )

    def matches(self, c, rows):
        with self.using(c):
            return all(
                i["id"] in self and self[i["id"]].price_kzt == i["price"] for i in rows
            )
