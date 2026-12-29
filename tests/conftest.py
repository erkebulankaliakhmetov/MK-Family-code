from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app import main, worker
from app.config import TZ, cfg
from app.security import Limit

AT = datetime(2026, 12, 26, 13, 0, tzinfo=TZ)


@pytest.fixture(autouse=True)
def isolate(monkeypatch, tmp_path):
    for name in type(cfg).model_fields:
        monkeypatch.setattr(cfg, name, type(cfg).model_fields[name].default)
    monkeypatch.setattr(cfg, "DATABASE_URL", "sqlite:///" + str(tmp_path / "test.db"))
    monkeypatch.setattr(main, "limits", Limit())
    monkeypatch.setattr(worker, "limit", Limit())
    monkeypatch.setattr(main, "auth", {})
    monkeypatch.setattr(worker, "start", lambda stop: [])
    monkeypatch.setattr(worker.service, "now", lambda: AT)


@pytest.fixture
def client():
    with TestClient(main.app) as c:
        c.headers.update({"X-MK": "web"})
        c.get("/api/state")
        yield c
