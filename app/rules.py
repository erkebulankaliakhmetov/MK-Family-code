import re
from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .config import TZ
from .ingredients import conflict
from .menu import DEL, MENU, REST, norm


def now():
    return datetime.now(TZ)


def money(n):
    return f"{n:,} ₸".replace(",", " ")


def zone_of(text):
    s = norm(text)
    if re.search(
        r"нур ?сити|nur ?city|келеш[еэ]к|келешек|keleshek|зареч(?:н|к)|zarechn|пригород|за город|загород|кала сырт|каладан тыс|кала шет",
        s,
    ):
        return "suburb"
    if re.search(
        r"\b(город|в городе|по городу|городская|кала|кала иши|кала ишинде|city)\b", s
    ):
        return "city"


def minute(s):
    h, m = map(int, s.split(":"))
    return h * 60 + m


def windows(branch, now):
    a, b = minute(branch["opens"]), minute(branch["closes"])
    # Закрытие в 01:00 относится к следующим суткам. Проверяем и вчерашнюю смену.
    if b <= a:
        b += 1440
    for i in range(-1, 4):
        day = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=i)
        yield day + timedelta(minutes=a), day + timedelta(minutes=b)


def opened(branch, now):
    return any(a <= now < b for a, b in windows(branch, now))


def earliest(branch, now, mode="pickup", target=None):
    """A full preparation interval inside the branch window. Closing is exclusive."""
    interval = timedelta(minutes=DEL["min_minutes"])
    for start, end in windows(branch, now):
        t = max(max(now, start) + interval, target or now)
        if t.second or t.microsecond:
            t = t.replace(second=0, microsecond=0) + timedelta(minutes=1)
        if mode == "delivery":
            day = t.replace(hour=0, minute=0, second=0, microsecond=0)
            left, right = [
                day + timedelta(minutes=minute(DEL[k])) for k in ("opens", "closes")
            ]
            if t >= right:
                left += timedelta(days=1)
            t = max(t, left)
        if t < end:
            return t
    raise ValueError("No slot")


def choose(r, now, mode=None, target=None, branch=None):
    branches = REST[r]["branches"]
    return min(
        (earliest(b, now, mode, target), i)
        for i, b in enumerate(branches)
        if branch is None or branch == i
    )


def immediate(r, now, mode=None):
    t, i = choose(r, now, mode)
    return opened(REST[r]["branches"][i], now) and t <= now + timedelta(
        minutes=DEL["min_minutes"] + 1
    )


def quote(sub, mode, zone):
    if mode == "pickup":
        return dict(subtotal=sub, fee=0, minimum=sub, total=sub, left=0)
    threshold = DEL.get("free_from_" + str(zone) + "_kzt")
    free = bool(threshold and sub >= threshold)
    # Нижняя граница для бюджета не является подтверждённым тарифом.
    low = 0 if free or mode != "delivery" else DEL["courier_from_kzt"]
    return dict(
        subtotal=sub,
        fee=0 if free else None,
        minimum=sub + low,
        total=sub if free else None,
        left=max(0, threshold - sub) if threshold else None,
    )


class State(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    lang: Literal["ru", "kk"] = "ru"
    rest: str | None = None
    branch: int | None = None
    budget: int | None = Field(None, gt=0, le=10_000_000)
    guests: int | None = Field(None, gt=0, le=100)
    mode: Literal["pickup", "delivery"] | None = None
    zone: Literal["city", "suburb"] | None = None
    address: str = ""
    target: datetime | None = None
    pay: Literal["cash", "card", "kaspi"] | None = None
    comment: str = ""
    restriction: str = ""
    mild: bool = False
    hot: bool = False
    cart: dict[str, int] = {}
    offer: dict[str, int] = {}
    choices: list[str] = []
    choice_qty: int = 1
    extra: str = ""
    declined: bool = False
    waiting: str = ""
    review: dict | None = None
    last: str = ""
    query: str = ""
    mood: str = ""
    cuisine: str = ""
    voice: str = ""
    voice_mode: Literal["auto", "kk", "ru"] = "auto"
    favorites: list[str] = []
    low_first: bool = False
    menu_changed: bool = False
    skipped: list[str] = []
    requested: list[tuple[str, int]] = []
    previous_cart: dict[str, int] | None = None
    past_sets: list[list[str]] = []

    def tr(self, ru, kk):
        return kk if self.lang == "kk" else ru

    @property
    def restaurant(self):
        return MENU[next(iter(self.cart))].restaurant if self.cart else self.rest


def check_cart(cart):
    if not cart or len(cart) > 20:
        raise ValueError("cart")
    rows = []
    for code, n in cart.items():
        if code not in MENU or type(n) != int or not 1 <= n <= 100:
            raise ValueError("quantity")
        rows.append(MENU[code].card(n))
    if len({i["restaurant"] for i in rows}) != 1:
        raise ValueError("restaurant")
    return rows


def subtotal(cart):
    return sum(i["price"] * i["qty"] for i in check_cart(cart)) if cart else 0


def totals(s, cart=None):
    return quote(subtotal(s.cart if cart is None else cart), s.mode, s.zone)


def snapshot(s, when):
    rows = check_cart(s.cart)
    r = rows[0]["restaurant"]
    if any(conflict(MENU[k]) for k in s.cart):
        raise ValueError("description")
    if (
        s.restriction
        or not s.mode
        or not s.pay
        or s.branch is None
        or not 0 <= s.branch < len(REST[r]["branches"])
    ):
        raise ValueError("details")
    if s.mode == "delivery" and (not s.zone or not s.address):
        raise ValueError("delivery")
    b = REST[r]["branches"][s.branch]
    cost = totals(s)
    if s.budget and cost["minimum"] > s.budget:
        raise ValueError("budget")
    return dict(
        restaurant=r,
        branch=b["address"],
        items=rows,
        mode=s.mode,
        zone=s.zone if s.mode == "delivery" else None,
        address=s.address if s.mode == "delivery" else "",
        time=when.isoformat(),
        payment=s.pay,
        comment=s.comment,
        budget=s.budget,
        guests=s.guests,
        **cost,
    )


def valid_review(s, now):
    if not s.review:
        return False
    try:
        t = datetime.fromisoformat(s.review["time"]).astimezone(TZ)
        return (
            s.review == snapshot(s, t)
            and choose(s.restaurant, now, s.mode, t, s.branch)[0] == t
        )
    except (KeyError, TypeError, ValueError, IndexError):
        return False
