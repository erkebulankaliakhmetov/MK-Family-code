from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from app import service
from app.config import cfg
from app.providers.base import Inbound
from app.security import password_hash


def talk(c, *lines):
    for text in lines:
        response = c.post("/api/chat", json={"text": text, "id": uuid4().hex})
        assert response.status_code == 200
    return response.json()


def auth(c):
    cfg.ADMIN_PASSWORD_HASH = password_hash("temporary test only")
    assert (
        c.post("/api/login", json={"password": "temporary test only"}).status_code
        == 200
    )


def test_admin(client):
    assert client.get("/api/operator").status_code == 401
    assert client.post("/api/login", json={"password": "abc"}).status_code == 503
    auth(client)
    assert client.get("/api/operator").status_code == 200
    client.post("/api/logout", json={})
    assert client.get("/api/operator").status_code == 401


def test_limit(client):
    for _ in range(6):
        client.post("/api/login", json={"password": "test"})
    assert client.post("/api/login", json={"password": "test"}).status_code == 429


def test_web_idempotent(client):
    data = {"text": "Добавь MK007", "id": "unique-test"}
    for _ in range(2):
        assert client.post("/api/chat", json=data).status_code == 200
    assert client.get("/api/state").json()["cart"][0]["qty"] == 1
    assert not talk(client, "/new")["history"][:-1]


def test_csrf(client):
    client.headers.pop("X-MK")
    assert (
        client.post("/api/chat", json={"text": "Что", "id": "unique-test"}).status_code
        == 403
    )


def test_checkout(client):
    auth(client)
    res = talk(
        client,
        "/add MK007 1",
        "/yes",
        "/checkout",
        "/delivery",
        "/suburb",
        "Нур-Сити, дом 77",
        "/soon",
        "/cash",
        "/skip",
        "/confirm",
    )
    assert not res["cart"]

    def tick(action, expected=200, **kw):
        row = client.get("/api/operator").json()["tickets"][0]
        r = client.post(
            "/api/operator/" + row["code"],
            json=dict(action=action, version=row["updated"], **kw),
        )
        assert r.status_code == expected

    tick("confirmed", 409)
    tick("fee", fee=800)
    tick("confirmed", 409)
    talk(client, "Согласен с доставкой")
    tick("confirmed")
    tick("message", message="Ваш заказ принят")
    tick("cooking")
    tick("paid")
    tick("done")
    tick("cancelled", 409)
    stats = client.get("/api/operator").json()
    assert stats["accepted"] == stats["offers"] == stats["count"] == 1
    t = stats["tickets"][0]
    assert t["data"]["total"] == 4480 and t["status"] == "done" and t["paid"]
    assert "Ваш заказ принят" in str(client.get("/api/state").json())


def test_no_fee_above_cap(client):
    talk(
        client,
        "Хочу донер до 4000 тенге",
        "/add MK007 1",
        "/checkout",
        "/delivery",
        "/city",
        "Улица Мира 1",
        "/soon",
        "/cash",
        "/skip",
        "/confirm",
    )
    auth(client)
    row = client.get("/api/operator").json()["tickets"][0]
    r = client.post(
        "/api/operator/" + row["code"],
        json=dict(action="fee", fee=2000, version=row["updated"]),
    )
    assert r.status_code == 409 and r.json()["detail"] == "budget"


def test_order_cancel(client):
    talk(
        client,
        "/add MK007 1",
        "/checkout",
        "/pickup",
        "/soon",
        "/card",
        "/skip",
        "/confirm",
        "Отмени заказ",
    )
    assert service.dashboard()["tickets"][0]["status"] == "cancelled"


def test_cart_web(client):
    assert talk(client, "/add MK007 1", "/set MK007 3")["cost"]["subtotal"] == 8970
    assert talk(client, "/add MK065 1")["cost"]["subtotal"] == 8970
    assert not talk(client, "/remove MK007")["cart"]


def test_concurrent(client):
    text = "Добавь MK007"
    with ThreadPoolExecutor(5) as pool:
        list(
            pool.map(
                lambda n: service.process("web", Inbound("same", "one", text)),
                range(10),
            )
        )
    assert service.view("one")["cart"][0]["qty"] == 1


def test_menu(client):
    data = client.get("/api/menu").json()
    assert len(data["restaurants"]) == 8
    assert all("old_price_kzt" not in x for x in data["items"])
    assert client.get("/api/menu?q=MK007").json()["items"][0]["price"] == 2990


def test_checkout_help(client):
    talk(client, "Аллергия на орехи")
    assert service.dashboard()["tickets"][0]["kind"] == "help"
    assert not talk(client, "Добавь MK007")["cart"]


def test_limit_message(client):
    assert (
        client.post("/api/chat", json={"text": "x" * 901, "id": "12345678"}).status_code
        == 422
    )
    assert (
        client.post(
            "/api/chat", json={"text": "корзина", "id": "12345678", "price": 0}
        ).status_code
        == 422
    )
