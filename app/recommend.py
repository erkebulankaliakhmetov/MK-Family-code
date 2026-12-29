"""Find one-restaurant bundles. A unit is a menu item, not an invented serving weight."""

import re
from itertools import product

from .ingredients import conflict
from .menu import MENU, REST, norm, search
from .rules import immediate, quote, subtotal


def mild_ok(d, s):
    if conflict(d):
        return False
    if s.hot:
        return d.spiciness == "острое"
    return not s.mild or not (
        d.spicy
        or d.spiciness == "острое"
        or re.search("острым пер|пикант|остринк", d.spiciness_note)
    )


def serves(d):
    name = norm(d.name)
    if "двоих" in name or "на 2 персоны" in name:
        return 2
    if "на 4х" in name or "от 4 человек" in name:
        return 4
    if "на 3 4х" in name:
        return 3
    return 1


def candidates(s, now, q=""):
    options = (
        search(q)
        if q
        else [
            d
            for d in MENU.values()
            if d.kind == "main"
            and d.category not in ("Детское меню", "Блюда на компанию")
            and not re.search(r"на \d|ассорти", d.name.lower())
        ]
    )
    options = [d for d in options if d.id not in s.skipped and mild_ok(d, s)]
    if q in {
        "чай",
        "кофе",
        "айран",
        "вода",
        "кола",
        "сок",
        "компот",
        "лимонад",
        "напиток",
    }:
        options = [d for d in options if d.kind == "drink"]
    if q == "суп":
        options = [d for d in options if d.category != "Хлеб"]
    if q in {"бургер", "донер", "суп", "плов"}:
        regular = [
            d
            for d in options
            if "детск" not in norm(d.category + " " + d.name)
            and not norm(d.name).startswith("сэндвич")
        ]
        if regular:
            options = regular
    preferred = s.restaurant

    def rating(d):
        r = d.restaurant
        score = 100 if r == preferred else 0
        if s.cuisine and s.cuisine in norm(REST[r]["cuisine"]):
            score += 25
        if s.mood == "office" and d.category in (
            "Горячие блюда",
            "Воккер",
            "Донер Кебаб",
            "Паста",
            "Чикен",
        ):
            score += 9
        if s.mood == "party" and ("семейн" in REST[r]["cuisine"] or r == "Sarqyt"):
            score += 9
        if s.mood == "light" and (d.kind == "salad" or d.category == "Супы"):
            score += 10
        if s.mood == "hearty" and d.weight_g and d.weight_g >= 350:
            score += 8
        if not q and d.category in (
            "Горячие блюда",
            "Донер Кебаб",
            "Основные блюда",
            "Паста",
            "Воккер",
        ):
            score += 4
        if not q and "завтрак" in d.category.lower():
            score += 5 if (s.target or now).hour < 11 else -6
        return score

    immediate_set = {r for r in REST if immediate(r, now, s.mode)}
    if not s.target:
        active = [d for d in options if d.restaurant in immediate_set]
        if active and (
            not preferred
            or not any(d.restaurant == preferred for d in options)
            or preferred in immediate_set
        ):
            options = active
    if preferred and any(d.restaurant == preferred for d in options):
        options = [d for d in options if d.restaurant == preferred]
    if s.low_first:
        return sorted(options, key=lambda d: (d.price_kzt, -rating(d)))
    return sorted(options, key=lambda d: (-rating(d), d.id not in s.favorites))


def contains_drink(d):
    return d.kind == "drink" or re.search(
        r"кола|айс ти|компот|айран|напит|сок |лимонад|морс|фанта|чай\b|вода|капучино|кофе",
        norm(d.composition),
    )


def bundles(s, now, q=""):
    pool = candidates(s, now, q)
    if not pool:
        return None, None
    guests = s.guests or 1
    best, closest = None, None
    extras = {}
    for r in {d.restaurant for d in pool}:
        local = [
            d
            for d in MENU.values()
            if d.restaurant == r and not conflict(d) and (not s.mild or mild_ok(d, s))
        ]
        drinks = sorted(
            (
                d
                for d in local
                if d.kind == "drink"
                and re.search("вод[аы]|айран|сок|бонаква|морс|компот", norm(d.name))
                and (d.volume_ml or 0) <= 600
            ),
            key=lambda d: d.price_kzt,
        )
        sides = sorted(
            (
                d
                for d in local
                if d.category in ("Гарнир", "Гарниры", "Салаты", "Салат")
                and not re.search("лепеш|наггет", norm(d.name))
            ),
            key=lambda d: d.price_kzt,
        )
        extras[r] = ([None] + drinks[:3], [None] + sides[:3])
    for rank, d in enumerate(pool):
        n = (guests + serves(d) - 1) // serves(d)
        drinks, sides = extras[d.restaurant]
        if contains_drink(d) or d.kind not in ("main", "combo"):
            drinks = [None]
        if (
            d.kind != "main"
            or not re.search(
                "мангал|шашлык|шницель|стейк|кебаб|куриц|котлет|люля|говядин",
                norm(d.name),
            )
            or re.search(
                "рис|картоф|фри|донер|пицц|паста|лапша|дурум|бургер", norm(d.name)
            )
        ):
            sides = [None]
        if not s.budget or s.declined or s.hot:
            drinks = sides = [None]
        # Перебираем только осмысленные дополнения того же ресторана, включая вариант без них.
        for drink, side in product(drinks, sides):
            cart = {d.id: n}
            for extra in (drink, side):
                if extra:
                    cart[extra.id] = guests
            sub = subtotal(cart)
            cost = quote(sub, s.mode, s.zone)["minimum"]
            if closest is None or cost < closest[0]:
                closest = (cost, cart)
            if s.budget and cost > s.budget:
                continue
            # Вес влияет на ранжирование, но не используется для пересчёта людей в порции.
            weight = min(450, d.weight_g or 200)
            score = (
                weight // 30
                + (10 if drink else 0)
                + (7 if side else 0)
                - min(rank, 300) * (0.18 if not q else 0.65)
            )
            if s.cuisine and s.cuisine in norm(REST[d.restaurant]["cuisine"]):
                score += 35
            if s.mood == "light" and d.category == "Супы":
                score += 15
            if s.mood == "party" and "семейн" in REST[d.restaurant]["cuisine"]:
                score += 14
            if (
                "завтрак" in d.category.lower()
                and (s.target or now).hour >= 11
                and not q
            ):
                score -= 25
            val = (-cost, score) if s.low_first else (score, -cost)
            if best is None or val > best[0]:
                best = (val, cart)
    return best[1] if best else None, closest


def upsell(s):
    if s.extra or s.declined or not s.cart or s.restriction:
        return None
    rows = [MENU[k] for k in s.cart]
    hasdrink = any(map(contains_drink, rows))
    hassweet = any(
        i.kind == "sweet" or re.search("десерт|торт|чизкейк", i.composition.lower())
        for i in rows
    )
    if hasdrink and hassweet:
        return None
    preferences = (
        ["sweet", "salad", "side"] if hasdrink else ["drink", "salad", "sweet", "side"]
    )

    def score(i):
        match = 0
        if any("донер" in norm(d.name) for d in rows) and "айран" in norm(i.name):
            match = 2
        if any("плов" in norm(d.name) for d in rows) and re.search(
            "чай|компот", norm(i.name)
        ):
            match = 2
        if "вод" in norm(i.name):
            match = -1
        return preferences.index(i.kind), -match, i.price_kzt

    suitable = [
        d
        for d in MENU.values()
        if d.restaurant == s.restaurant
        and d.kind in preferences
        and d.id not in s.cart
        and not (hassweet and d.kind == "sweet")
        and not conflict(d)
        and (not s.mild or mild_ok(d, s))
        and d.category != "Соусы"
    ]
    if s.budget:
        suitable = [
            d
            for d in suitable
            if quote(subtotal(s.cart) + d.price_kzt, s.mode, s.zone)["minimum"]
            <= s.budget
        ]
    return min(suitable, key=score, default=None)
