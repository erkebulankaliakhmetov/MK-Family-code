"""The CSV is an independent audit copy. Only the JSON supplies transaction data."""

import csv
import json
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, PositiveInt
from rapidfuzz import fuzz

from .config import ROOT
from .ingredients import conflict, hints, mentioned_ingredients
from .inventory import Inventory
from .translation import WORDS, food_query, norm

# Only titles are translated. IDs, prices and order data always come from MENU.
KAZAKH = {
    norm(title): translated
    for title, translated in json.loads(
        Path(__file__).with_name("menu_kk.json").read_text(encoding="utf-8")
    ).items()
}


class Dish(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    id: str = Field(pattern=r"^MK\d{3,6}$")
    restaurant: str
    category: str
    name: str = Field(min_length=1)
    price_kzt: PositiveInt
    old_price_kzt: PositiveInt | None
    portion: str
    weight_g: PositiveInt | None
    volume_ml: PositiveInt | None
    composition: str
    spicy: str
    main_protein_auto: str
    source_url: str
    description: str = ""
    spiciness: str = Field("", pattern=r"^(острое|неострое|)$")
    spiciness_note: str = ""

    @property
    def available(self):
        # Unverified drinks and age-restricted products stay out of checkout.
        s = self.name.lower()
        return not (
            re.search(
                r"ред булл|red bull|энергетик|алкогол|\b(?:вино|пиво|водка|виски|коньяк|ром|шампанское)\b",
                s,
            )
            or (
                "напитки" in self.category.lower()
                and re.match(r"мохито|кумыс|кымыз|шубат", s)
            )
        )

    @property
    def kind(self):
        cat, name = self.category.lower(), self.name.lower()
        if (
            "напитки" in cat
            or cat in ("лимонады", "авторский чай")
            or re.match("латте|лимонад|айс ти|чай ", name)
        ):
            return "drink"
        if cat in ("десерты", "пахлава", "сладости к чаю", "снеки", "сладкие завтраки"):
            return "sweet"
        if "салат" in cat or name.startswith("салат"):
            return "salad"
        if cat == "комбо":
            return "combo"
        if (
            cat in ("хлеб", "выпечка", "выпечка и хлеб", "гарниры", "гарнир", "соусы")
            or "закуски" in cat
            or re.match("стрипсы|наггетсы|сырные палочки|онигири", name)
        ):
            return "side"
        return "main"

    @property
    def name_kk(self):
        return KAZAKH.get(norm(self.name), self.name)

    def card(self, qty=1):
        return dict(
            id=self.id,
            name=self.name,
            name_kk=self.name_kk,
            price=self.price_kzt,
            restaurant=self.restaurant,
            category=self.category,
            portion=self.portion,
            qty=qty,
            kind=self.kind,
            spicy=self.spicy,
            composition=self.composition,
            heat=self.spiciness,
            note=self.spiciness_note,
            review=conflict(self),
        )


def audit(folder: Path = ROOT / "data"):
    path = folder / "MK_Family_menu_database"
    raw = json.loads(path.with_suffix(".json").read_text(encoding="utf-8-sig"))
    with path.with_suffix(".csv").open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
    errors = []
    indexed = {i["id"]: i for i in rows}
    menu = raw["menu"]
    counts = Counter(i["restaurant"] for i in menu)
    restaurants = {r["name"]: r for r in raw["restaurants"]}
    if set(reader.fieldnames or []) not in (
        set(Dish.model_fields),
        set(Dish.model_fields) - {"description", "spiciness", "spiciness_note"},
    ):
        errors.append("CSV: столбцы")
    if len(indexed) != len(rows):
        errors.append("CSV: повторы ID")
    if len(set(i["id"] for i in menu)) != len(menu):
        errors.append("JSON: повторы ID")
    if set(indexed) != set(i["id"] for i in menu):
        errors.append("Списки ID не совпадают")
    if (
        raw["currency"] != "KZT"
        or len(restaurants) != 8
        or len(raw["restaurants"]) != 8
        or set(counts) != set(restaurants)
    ):
        errors.append("Рестораны или валюта")
    for name, r in restaurants.items():
        if counts[name] != r["positions"] or not r["branches"]:
            errors.append(name + ": число позиций или филиалы")
        for b in r["branches"]:
            if not b["address"] or not all(
                re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d|24:00", b[k])
                for k in ("opens", "closes")
            ):
                errors.append(name + ": часы")
    for i in menu:
        if i.get("spiciness") and (i["spiciness"] == "острое") != (i["spicy"] == "да"):
            errors.append(i["id"] + ": острота")
        try:
            Dish.model_validate(i)
        except ValueError:
            errors.append(i["id"] + ": схема JSON")
        if i["source_url"] != restaurants.get(i["restaurant"], {}).get("source_url"):
            errors.append(i["id"] + ": URL")
        for key, value in i.items():
            expected = "" if value is None else str(value)
            actual = indexed.get(i["id"], {}).get(key)
            if expected != actual:
                errors.append(f"{i['id']} {key}: JSON={expected!r}, CSV={actual!r}")
    return raw, dict(
        date=raw["updated"],
        json_rows=len(menu),
        csv_rows=len(rows),
        unique_ids=len({i["id"] for i in menu}),
        restaurants=counts,
        branches=sum(len(r["branches"]) for r in restaurants.values()),
        min_price=min(i["price_kzt"] for i in menu),
        max_price=max(i["price_kzt"] for i in menu),
        **{
            "known_" + k: sum(bool(i[k]) for i in menu)
            for k in ("spicy", "composition", "weight_g", "volume_ml", "old_price_kzt")
        },
        errors=errors,
    )


RAW, REPORT = audit()
if __name__ == "__main__":
    print(json.dumps(REPORT, ensure_ascii=False, indent=2))
if REPORT["errors"]:
    raise ValueError(REPORT["errors"])
REST = {r["name"]: r for r in RAW["restaurants"]}
ALL = {i["id"]: Dish(**i) for i in RAW["menu"]}
MENU = Inventory({k: d for k, d in ALL.items() if d.available})
DEL = RAW["delivery"]


TITLES = {}
for dish in MENU.values():
    for title in {norm(dish.name), norm(dish.name_kk)}:
        TITLES.setdefault(title, []).append(dish)


ALIASES = [
    ("taksim fast food", "taksim", "таксим", "таксым"),
    ("wok point", "вок поинт", "вок пойнт", "вокпоинт"),
    ("friday", "фрайдей", "фрайдэй"),
    ("nan cakes bakes", "нан кейкс", "nan", "нан кейк"),
    ("afsona", "афсона", "афсоны", "афсоне"),
    (
        "afsona family",
        "афсона фэмили",
        "афсона фемили",
        "афсона фамили",
        "афсона фэмили",
    ),
    ("sarqyt", "саркыт", "sarkyt"),
    (
        "traveler s coffee",
        "travelers coffee",
        "traveler",
        "тревелерс",
        "травелерс",
        "трэвелерс",
        "тревеллерс",
    ),
]
ALIASES = sorted(
    [(a, r) for r, aa in zip(REST, ALIASES) for a in aa], key=lambda v: -len(v[0])
)


def detect_rest(s):
    s = " " + norm(s) + " "
    for a, r in ALIASES:
        if " " + a + " " in s:
            return r
    return None


# Colloquial spellings and stems used only by the search index.
SYN = {
    "донер": ["донир", "doner", "шаверма", "донербарма"],
    "бешбармак": ["етасу"],
    "ролл": ["суши"],
    "кофе": ["coffee"],
    "пицца": ["pizza"],
    "куриц": ["курица"],
    "говядин": ["говядина"],
    "напит": ["напиток"],
    "десерт": ["десерта", "сладкое", "сладкого", "татти"],
    "рыб": ["рыба"],
    "комбо": ["сет"],
    "суп": ["шурпа", "шорпа"],
    "пельмени": ["чучвара"],
}
TOKENS = {norm(a): k for k, aa in SYN.items() for a in aa}

# Menu hints use ingredient families, while the text index also uses stems.
# Keep both levels: "семга" must still match the fish species in the name.
PROTEIN_FAMILY = {
    "курица": "курица",
    "чикен": "курица",
    "цыпленок": "курица",
    "говядина": "говядина",
    "телятина": "говядина",
    "баранина": "баранина",
    "ягненок": "баранина",
    "конина": "конина",
    "рыба": "рыба",
    "лосось": "рыба",
    "семга": "рыба",
    "осетрина": "рыба",
    "форель": "рыба",
    "тунец": "рыба",
    "судак": "рыба",
    "креветки": "морепродукты",
    "морепродукты": "морепродукты",
}
_INDEX_PROTEINS = {TOKENS.get(k, k): v for k, v in PROTEIN_FAMILY.items()}


def protein_terms(q):
    return [w for w in food_query(q).split() if w in PROTEIN_FAMILY]


def keep_ingredients(q):
    """A similar dish is a bad substitute for an explicit protein request."""
    return bool(
        protein_terms(q)
        or re.search(
            r"\b(?:баран|говяж|говяд|курин|куриц|конин|ягн|инд[ею]|свин|утк|крол|верблю|оленин|казы|коян|шошка|уйрек|туйе|куркетауык|мяс|тофу)\w*",
            norm(q),
        )
    )


KNOWN = {TOKENS.get(w, w) for w in WORDS.values()} | set(TOKENS.values())
CONNECTORS = {
    "и",
    "из",
    "на",
    "по",
    "со",
    "с",
    "в",
    "для",
    "мен",
    "пен",
    "бен",
    "жане",
    "а",
    "the",
    "косылган",
    "жасалган",
    "берилетин",
}


@lru_cache(maxsize=5000)
def tokens(s):
    return tuple(TOKENS.get(w, w) for w in food_query(s).split() if w not in CONNECTORS)


@lru_cache(maxsize=2000)
def index(d):
    words = list(tokens(d.name))
    if re.search("американо|эспрессо|капучино|латте|раф ", d.name.lower()):
        words.append("кофе")
    if "роллы" == d.category.lower() and "онигири" not in d.name.lower():
        words.append("ролл")
    if re.search("лосос|семг|сазан|судак|осетрин|рыб", d.name.lower()):
        words.append("рыб")
    if "чикен" in words:
        words.append("куриц")
    # A translated title can contain useful food terms absent from a brand name.
    # Only include dictionary words, not arbitrary fragments of the translation.
    for term in food_query(d.name_kk).split():
        word = TOKENS.get(term, term)
        if term in WORDS and word not in words:
            words.append(word)
    for tag in hints(d):
        token = TOKENS.get(tag, tag)
        if token not in words and not any(w.startswith(token) for w in words):
            words.append("~" + token)
    return words, tokens(d.category)


def similarity(a, b):
    if a == b:
        return 100
    if min(len(a), len(b)) < 3:
        return 0
    if a in KNOWN and b in KNOWN:
        return 0
    if a == "чай" and b.startswith("чайхан"):
        return 0
    if b.startswith(a) or (a == "бургер" and a in b):
        return 94
    # Do not "correct" a recognized ingredient to a similar-looking word.
    if a in KNOWN:
        return 0
    if (
        len(a) >= 4
        and a[:4] == b[:4]
        and a[: max(4, len(a) - 2)] == b[: max(4, len(a) - 2)]
    ):
        return 88
    return fuzz.ratio(a, b)


def search(q):
    return _search(q, MENU.revision.get())


# Only use positive, literal mentions to refine an already named dish.
# The ingredients are hints from the restaurant, never an allergy guarantee.
DETAILS = {
    "грибы",
    "тыква",
    "картофель",
    "лук",
    "помидор",
    "чеснок",
    "овощи",
    "морковь",
    "нут",
    "изюм",
    "яйцо",
    "перец",
    "сыр",
    "зелень",
    "баклажан",
    "лапша",
    "филе",
    "корейка",
    "мякоть",
    "грудка",
    "бедро",
    "крылышки",
    "углях",
    "гриль",
    "креветки",
    "кальмар",
    "форель",
}


@lru_cache(maxsize=2000)
def menu_details(d):
    text = norm(mentioned_ingredients(d.composition or d.description))
    text = re.split(r"\b(?:без|вместо|по желанию|можно добавить|не содержит)\b", text)[
        0
    ]
    text = re.sub(r"\b(?:картофелем|картошечкой)\b", "картофель", text)
    text = re.sub(r"\bнут(?:ом|а)\b", "нут", text)
    text = re.sub(r"\bизюм(?:ом|а)\b", "изюм", text)
    return frozenset(food_query(text).split())


@lru_cache(maxsize=256)
def _search(q, revision):
    if q.upper() in ALL:
        return [MENU[q.upper()]] if q.upper() in MENU else []
    want = tokens(q)
    if not want:
        return []
    exact = {dish.id for dish in TITLES.get(norm(q), ())}
    if len(want) > 12:
        return sorted(
            (MENU[k] for k in exact if k in MENU), key=lambda d: (d.price_kzt, d.id)
        )
    required = {_INDEX_PROTEINS[w] for w in want if w in _INDEX_PROTEINS}
    anchored = bool(DISH_TYPES.intersection(want) or required)
    found = []
    for d in MENU.values():
        if d.id in exact:
            found.append((-120, d.price_kzt, d.id, d))
            continue
        # A mixed platter or a generic "meat" description cannot stand in for
        # one requested meat. Explicit menu titles and IDs are still reachable.
        # Preserve literal name conflicts for the operator handoff. They
        # remain excluded from recommendations by mild_ok().
        if (
            required
            and dish_proteins(d) != required
            and not (want == tokens(d.name) and conflict(d))
        ):
            continue
        name, cat = index(d)
        scores = []
        for w in want:
            score = max(
                (
                    (
                        similarity(w, b[1:]) - 12
                        if b.startswith("~")
                        else similarity(w, b)
                    )
                    for b in name
                ),
                default=0,
            )
            if w in (
                "напит",
                "салат",
                "суп",
                "десерт",
                "завтрак",
                "комбо",
                "гарнир",
                "выпечка",
                "паста",
                "хлеб",
                "лимонад",
                "ролл",
                "основные",
                "горячие",
                "детское",
                "закуски",
                "соус",
                "мангал",
            ):
                score = max(score, max((similarity(w, b) - 5 for b in cat), default=0))
            if score < 79 and anchored and w in DETAILS and w in menu_details(d):
                score = 81
            if score < 79:
                break
            scores.append(score)
        else:
            rank = (
                sum(scores) / len(want)
                + (12 if sorted(want) == sorted(tokens(d.name)) else 0)
                + (4 if name and want[0] == name[0] else 0)
            )
            found.append((-rank, d.price_kzt, d.id, d))
    return [x[-1] for x in sorted(found)]


@lru_cache(maxsize=2000)
def dish_proteins(d):
    return frozenset(hints(d))


# If a modifier cannot be satisfied, suggest the same type of dish only.
# «Ірімшік қосылған пицца» may lead to other pizzas, never to cheese soup.
DISH_TYPES = {
    "донер",
    "пицца",
    "ролл",
    "бургер",
    "рамен",
    "манты",
    "лагман",
    "плов",
    "паста",
    "бешбармак",
    "шашлык",
    "чай",
    "кофе",
    "суп",
    "салат",
    "каша",
    "сок",
    "вода",
    "комбо",
    "самса",
    "кебаб",
    "куырдак",
    "лапша",
    "пельмени",
    "омлет",
    "сырники",
    "блины",
    "баурсаки",
    "айран",
    "лимонад",
    "борщ",
}


def related_query(q):
    if keep_ingredients(q) or "шашлык" in tokens(q):
        return ""
    words = food_query(q).split()
    for group in (DISH_TYPES, {"рис", "картофель"}, KNOWN):
        for word in words:
            token = TOKENS.get(word, word)
            if (
                token in group
                and token not in {"жареный", "паровой", "газ", "негаз"}
                and search(word)
            ):
                return word
    return ""
