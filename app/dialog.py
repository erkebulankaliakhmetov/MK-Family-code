"""Provider-independent conversation state machine. External effects are committed in service.py."""

import re
from dataclasses import dataclass, field
from datetime import timedelta
from itertools import product

from . import ai
from .ingredients import conflict, heat_note, hints
from .language import (
    language,
    numbered,
    parameters,
    price_text,
    quantity,
    query_of,
    requested_title,
    restricted,
    translation_request,
)
from .menu import (
    DEL,
    DETAILS,
    DISH_TYPES,
    MENU,
    PROTEIN_FAMILY,
    REST,
    TITLES,
    keep_ingredients,
    norm,
    protein_terms,
    related_query,
    search,
    tokens,
)
from .recommend import bundles, candidates, mild_ok, serves, upsell
from .rules import (
    State,
    choose,
    immediate,
    money,
    opened,
    snapshot,
    totals,
    valid_review,
    zone_of,
)
from .security import attack, card_data
from .selection import match_list, parse_list
from .translation import PAIRS, food_query


@dataclass
class Reply:
    text: str = ""
    cards: list = field(default_factory=list)
    buttons: list = field(default_factory=list)
    events: list = field(default_factory=list)
    action: str = ""
    subject: str = ""
    ai_used: bool = False


def display_name(card, lang):
    name = card["name"]
    kk = card.get("name_kk", name)
    return f"{kk} ({name})" if lang == "kk" and kk != name else name


def rows_text(cards, numbered=False, *, lang="ru"):
    return "\n".join(
        (f"{i}. " if numbered else "")
        + f"{display_name(c, lang)} · {c['id']}"
        + (f" · {c['portion']}" if c["portion"] else "")
        + f"\n{c['qty']} × {money(c['price'])} = {money(c['price'] * c['qty'])}"
        for i, c in enumerate(cards, 1)
    )


def pricing(s, cost):
    tr = s.tr
    text = tr("Блюда", "Тағамдар") + " · " + money(cost["subtotal"])
    if s.mode == "delivery":
        if not s.zone:
            text += tr(
                "\nНужно уточнить зону доставки.", "\nЖеткізу аймағын нақтылау керек."
            )
        elif cost["fee"] == 0:
            text += tr(
                "\nДоставка бесплатно. Итого ", "\nЖеткізу тегін. Барлығы "
            ) + money(cost["total"])
        else:
            text += (
                tr("\nДоставка от ", "\nЖеткізу ")
                + money(DEL["courier_from_kzt"])
                + tr(
                    ". Тариф уточнит оператор.\nПредварительно от ",
                    " бастап. Тарифті оператор нақтылайды.\nАлдын ала ",
                )
                + money(cost["minimum"])
                + tr(". До бесплатной доставки ещё ", " бастап. Тегін жеткізуге тағы ")
                + money(cost["left"])
            )
    elif s.mode == "pickup":
        text += tr("\nИтого при самовывозе ", "\nӨзіңіз алсаңыз, барлығы ") + money(
            cost["total"]
        )
    else:
        text += tr(" без доставки", " (жеткізусіз)")
    if s.budget:
        text += tr("\nЛимит ", "\nШек ") + money(s.budget)
    return text


def food_note(s):
    if s.mild:
        return s.tr(
            "\nПо меню неострое. Исключил также перец при подаче и пикантные блюда. Кухня отметки не подтверждала.",
            "\nМәзір бойынша ащы емес. Бұрышпен берілетінін алып тастадым. Асүй растаған жоқ.",
        )
    if s.hot:
        return s.tr(
            "\nПо меню острое. Кухня не подтверждала.",
            "\nМәзірде ащы. Асүй растаған жоқ.",
        )
    return ""


def at(t):
    return t.strftime("%d.%m %H:%M")


def slot_note(s, r, now):
    t, i = choose(r, now, s.mode, s.target, s.branch if s.restaurant == r else None)
    closed = not opened(REST[r]["branches"][i], now)
    if not s.target and not closed and immediate(r, now, s.mode):
        return ""
    return (
        "\n"
        + (
            s.tr(
                "Сейчас закрыто. Только предзаказ. ",
                "Қазір жабық. Алдын ала тапсырыс. ",
            )
            if closed
            else ""
        )
        + (
            s.tr("Запрошенное время недоступно. ", "Сұралған уақыт қолжетімсіз. ")
            if s.target and s.target < t and s.target != now
            else ""
        )
        + s.tr("Получение не раньше ", "Ең ерте алу уақыты ")
        + at(t)
    )


def ask(s, key, ru, kk, options=()):
    s.waiting = key
    return Reply(s.tr(ru, kk), buttons=[[s.tr(a, b), c] for a, b, c in options])


def checkout(s, now):
    tr = s.tr
    if not s.cart:
        return Reply(
            tr("Корзина пока пуста. Что подобрать?", "Себет бос. Не таңдаймыз?")
        )
    if s.mild and any(not mild_ok(MENU[k], s) for k in s.cart):
        return Reply(tr("Уберите острую позицию.", "Ащы тағамды өшіріңіз."))
    if s.restriction:
        return Reply(
            tr(
                "Сначала нужна проверка состава оператором.",
                "Алдымен оператор құрамын тексеруі керек.",
            )
        )
    if not s.mode:
        return ask(
            s,
            "mode",
            "Как удобнее получить заказ? Напишите «Доставка» или «Самовывоз».",
            "Тапсырысты қалай аласыз? «Жеткізу» немесе «Өзім алып кетемін».",
            [
                ("Доставка", "Жеткізу", "/delivery"),
                ("Самовывоз", "Өзім аламын", "/pickup"),
            ],
        )
    b = REST[s.restaurant]["branches"]
    if len(b) == 1:
        s.branch = 0
    if s.branch is None:
        opts = [
            (f"{i + 1} · {r['address']} ({r['opens']}–{r['closes']})")
            for i, r in enumerate(b)
        ]
        return ask(
            s,
            "branch",
            "Выберите филиал по номеру.\n" + "\n".join(opts),
            "Филиал нөмірін таңдаңыз.\n" + "\n".join(opts),
            [(str(i + 1), str(i + 1), str(i + 1)) for i in range(len(b))],
        )
    if s.mode == "delivery":
        if not s.zone:
            return ask(
                s,
                "zone",
                "Город или пригород? Нур-Сити, Келешек и Заречный относятся к пригороду.",
                "Қала ма, қала сырты ма? Нұр-Сити, Келешек, Заречный қала сыртына кіреді.",
                [("Город", "Қала", "/city"), ("Пригород", "Қала сырты", "/suburb")],
            )
        if not s.address:
            return ask(
                s,
                "address",
                pricing(s, totals(s)) + "\nДля демо укажите вымышленные улицу и дом.",
                pricing(s, totals(s))
                + "\nСынақ үшін ойдан шығарылған көше мен үйді жазыңыз.",
            )
    if s.budget and totals(s)["minimum"] > s.budget:
        return Reply(
            pricing(s, totals(s))
            + tr(
                "\nВыше лимита. Измените корзину, бюджет или выберите самовывоз.",
                "\nШектен асты. Себетті, бюджетті өзгертіңіз немесе өзіңіз алып кетіңіз.",
            ),
            buttons=[[tr("Самовывоз", "Өзім аламын"), "/pickup"]],
            events=[("blocked", "budget")],
        )
    t, i = choose(s.restaurant, now, s.mode, s.target, s.branch)
    if not s.target or s.target < t:
        s.target = None
        # A little headroom for the following questions and confirmation.
        proposed = choose(
            s.restaurant, now + timedelta(minutes=5), s.mode, t, s.branch
        )[0]
        msg = (
            tr("Ближайшее время ", "Ең ерте уақыт ")
            + at(t)
            + tr(
                ". Напишите «Ближайшее» или время в формате 19:30. Можно указать «завтра».",
                ". «Ең жақын» деп жазыңыз немесе уақытты көрсетіңіз, мысалы «ертең 19:30».",
            )
        )
        return ask(s, "time", msg, msg, [(at(proposed), at(proposed), "/soon")])
    if not s.pay:
        return ask(
            s,
            "pay",
            "Как оплатите при получении? Наличные, карта или Kaspi. Не отправляйте реквизиты.",
            "Алу кезінде қалай төлейсіз? Қолма-қол, карта немесе Kaspi. Карта деректерін жібермеңіз.",
            [
                ("Наличные", "Қолма-қол", "/cash"),
                ("Карта", "Карта", "/card"),
                ("Kaspi", "Kaspi", "/kaspi"),
            ],
        )
    if not s.comment:
        return ask(
            s,
            "comment",
            "Добавьте комментарий или напишите «Без комментария».",
            "Пікір жазыңыз немесе «Пікір жоқ» деңіз.",
            [("Без комментария", "Пікір жоқ", "/skip")],
        )
    s.waiting = "review"
    s.review = snapshot(s, t)
    location = (
        tr("Самовывоз", "Өзім аламын")
        if s.mode == "pickup"
        else tr("Доставка", "Жеткізу")
        + " · "
        + (tr("город", "қала") if s.zone == "city" else tr("пригород", "қала сырты"))
        + " · "
        + s.address
    )
    pay = {
        "cash": tr("наличные", "қолма-қол"),
        "card": tr("карта", "карта"),
        "kaspi": "Kaspi",
    }[s.pay]
    return Reply(
        tr("Проверьте заказ", "Тапсырысты тексеріңіз")
        + f"\n{s.restaurant} · {b[i]['address']}\n"
        + rows_text(s.review["items"], lang=s.lang)
        + f"\n{location} · {at(t)}\n"
        + tr("Тестовая оплата при получении", "Алу кезіндегі сынақ төлемі")
        + f" · {pay}\n"
        + tr("Комментарий", "Пікір")
        + f" · {s.comment}\n"
        + pricing(s, s.review)
        + food_note(s)
        + tr(
            "\nЦены и время уточнит оператор. Для отправки напишите «Подтверждаю».",
            "\nБаға мен уақытты оператор нақтылайды. Жіберу үшін «Растаймын» деп жазыңыз.",
        ),
        buttons=[
            [tr("Подтверждаю", "Растаймын"), "/confirm"],
            [tr("Изменить заказ", "Тапсырысты өзгерту"), "/edit"],
            [
                tr("Изменить время", "Уақытты өзгерту"),
                "Измени время" if s.lang == "ru" else "Уақытты өзгерт",
            ],
            *(
                [[tr("Изменить адрес", "Мекенжайды өзгерту"), "/address"]]
                if s.mode == "delivery"
                else []
            ),
            [tr("Способ оплаты", "Төлем тәсілі"), "/pay"],
            [tr("Отменить", "Бас тарту"), "/cancel"],
        ],
    )


def clarify(s, d):
    reason = s.tr(
        "Название и описание расходятся. Уточняю у оператора, пока не добавляю.",
        "Атауы мен сипаттамасы сәйкес емес. Оператордан нақтылаймын, әзірге қоспаймын.",
    )
    summary = f"{display_name(d.card(), s.lang)} · {d.id} · {d.restaurant} · {money(d.price_kzt)}"
    return Reply(
        summary + "\n" + reason + "\n" + heat_note(d, s.lang == "kk"),
        events=[("blocked", "description")],
        action="help",
        subject=summary + " — сверить название с описанием. " + d.description[:350],
    )


def change(s, cart, accepted=False):
    tr = s.tr
    if s.restriction:
        return Reply(
            tr(
                "Ожидаем проверки состава. Напишите оператору.",
                "Құрам тексерілуде. Операторға жазыңыз.",
            )
        )
    if cart:
        for k in cart:
            if k in MENU and conflict(MENU[k]):
                return clarify(s, MENU[k])
        if any(i not in MENU or (s.mild and not mild_ok(MENU[i], s)) for i in cart):
            return Reply(
                tr(
                    "Не могу добавить эту позицию. Проверьте ID и ограничения.",
                    "Қоса алмаймын. Нөмір мен шектеуді тексеріңіз.",
                )
            )
        if len({MENU[k].restaurant for k in cart}) > 1:
            return Reply(
                tr(
                    "Один заказ из одного ресторана. Начните новый заказ для смены ресторана.",
                    "Бір тапсырыс бір мейрамханадан. Басқасы үшін жаңа тапсырыс бастаңыз.",
                ),
                events=[("blocked", "restaurants")],
            )
        try:
            cost = totals(s, cart)
        except ValueError:
            return Reply(
                tr(
                    "Допустимо от 1 до 100 штук, до 20 разных позиций.",
                    "1–100 дана, 20 түрлі тағамға дейін.",
                )
            )
        if s.budget and cost["minimum"] > s.budget:
            return Reply(
                tr("Не добавил. Выше бюджета.\n", "Қоспадым. Бюджеттен асады.\n")
                + pricing(s, cost),
                events=[("blocked", "budget")],
            )
    old = s.restaurant
    if cart != s.cart:
        s.previous_cart = s.cart.copy()
    s.past_sets = []
    s.cart = cart
    s.requested = []
    s.skipped = []
    s.low_first = False
    if s.cart:
        if old != s.restaurant:
            s.branch = None
        s.rest = s.restaurant
    s.offer = {}
    s.choices = []
    s.waiting = ""
    s.review = None
    out = basket(s)
    if accepted:
        out.events.append(("accepted", s.extra))
        s.declined = True
    s.extra = ""
    d = upsell(s)
    if d:
        s.extra = d.id
        out.text += (
            tr("\nДобавить к заказу ", "\nҚосайын ба, ")
            + tr(d.name, d.name_kk)
            + " · "
            + money(d.price_kzt)
            + "?"
            + tr(" Ответьте «Да» или «Нет».", " «Иә» немесе «Жоқ» деп жазыңыз.")
        )
        out.buttons.extend(
            [
                ["+ " + tr(d.name, d.name_kk), "/yes"],
                [tr("Нет, спасибо", "Жоқ, рақмет"), "/no"],
            ]
        )
        out.events.append(("offered", d.id))
    return out


def add(s, items):
    cart = s.cart.copy()
    for k, v in items.items():
        cart[k] = cart.get(k, 0) + v
    return change(s, cart, bool(s.extra and s.extra in items))


def basket(s):
    if not s.cart:
        return Reply(s.tr("Корзина пуста. Что подобрать?", "Себет бос. Не таңдаймыз?"))
    return Reply(
        s.tr("Корзина", "Себет")
        + " · "
        + s.restaurant
        + "\n"
        + rows_text([MENU[k].card(v) for k, v in s.cart.items()], lang=s.lang)
        + "\n"
        + pricing(s, totals(s))
        + s.tr(
            "\nНапишите «Оформить», когда будете готовы.",
            "\nДайын болсаңыз «Рәсімдеу» деп жазыңыз.",
        ),
        buttons=[[s.tr("Оформить", "Рәсімдеу"), "/checkout"]],
    )


# Composite requests must be resolved before keyword fallback. Keep every requested
# course in State.requested so a budget change can never drop one of the guests.
_MAIN_CATEGORIES = {
    "Основные блюда",
    "Горячие блюда",
    "Мангал",
    "Чикен",
    "Воккер",
    "Блюда на мангале",
    "Кебабы",
    "Блюда из печи",
    "Турецкая кухня",
    "Паста",
    "Паста и Азия",
    "Лагманы",
    "Азия",
    "Боулы",
    "Донер Кебаб",
    "Дурум",
    "Бургер",
    "Бургеры и сэндвичи",
    "Пицца",
    "Пицца/Пиде",
    "Пицца/бургеры",
    "Ролл/Бургер",
    "Круассан сэндвич",
}
_PROTEINS = {
    "курица": "тауық еті",
    "говядина": "сиыр еті",
    "баранина": "қой еті",
    "рыба": "балық",
    "конина": "жылқы еті",
}
_COURSES = {
    "суп": "сорпа",
    "второе": "негізгі тағам",
    "напиток": "сусын",
    "салат": "салат",
}


def main_course(d):
    return (
        d.kind == "main"
        and serves(d) == 1
        and (
            d.category in _MAIN_CATEGORIES
            or (
                d.category == "Спешл меню"
                and re.search(r"пельмен|паста|лапша|шницель|стейк|лагман", norm(d.name))
            )
        )
    )


def menu_words(text):
    words = food_query(numbered(price_text(text)))
    return re.sub(r"\bнапитк(?:а|у|ом|и|ов)\b", "напиток", words)


_GUEST_MARK = re.compile(
    r"\b(?:биреуи?миз|биримиз|биреуи|биринши(?:миз|си|ге)?|"
    r"(?:екинши|ушинши|тортинши)(?:миз|си|ге)?|"
    r"один(?: из нас)?|одна(?: из нас)?|одному|одной|друг(?:ой|ая|ому)|"
    r"(?:перв|втор|четверт)(?:ый|ой|ая|ому)|трет(?:ий|ья|ьему|ьей))\b"
    r"(?! (?:блюд\w*|тагам\w*|напит\w*|порци\w*))"
)
_NO_MEAT = re.compile(
    r"\b(?:ет(?:ти)? (?:жемей\w*|унатпай\w*)|етсиз|"
    r"без мяса|не (?:ест|ем|едим|хочет|любит) мяс[ао]|мяс[оа] не (?:ест|ем|едим))\b"
)
_MILD = re.compile(
    r"\b(?:не ?остр\w*|без остр\w*|а[щш]ысыз|"
    r"а[щш]ы(?:ны)?(?: (?:тагам|тамак|ас)\w*)? (?:емес|болмасын|унатпа\w*|жемей\w*|калама\w*)|"
    r"не (?:люб\w+|хоч\w+|ем|ест|едим) остр\w*|остр\w* не (?:люб\w+|ем|ест|едим))\b"
)
_GUEST_LABELS = {
    "meatless": ("без мяса по описанию", "сипаттамада ет көрсетілмеген"),
    "mild": ("неострое", "ащы емес"),
    "hot": ("острое", "ащы"),
    "hearty": ("сытное", "тойымды"),
    "курица": ("курица", "тауық еті"),
    "говядина": ("говядина", "сиыр еті"),
    "рыба": ("рыба", "балық"),
    "баранина": ("баранина", "қой еті"),
    "конина": ("конина", "жылқы еті"),
}


def guest_parts(s, z):
    """Keep each diner's constraints together, including negation in their clause."""
    marks = list(_GUEST_MARK.finditer(z))
    if len(marks) < 2:
        return None
    if not (
        _NO_MEAT.search(z) or _MILD.search(z) or re.search("тойымды|сытн|голод", z)
    ):
        return None
    result = []
    for i, mark in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(z)
        clause = z[mark.end() : end]
        flags = []
        if _NO_MEAT.search(clause):
            flags.append("meatless")
        if _MILD.search(clause):
            flags.append("mild")
        elif re.search(r"\b(?:а[щш]ы\w*|остр\w+)\b", clause):
            flags.append("hot")
        if re.search(r"тойымды|тойып|сытн|голод", clause):
            flags.append("hearty")
        words = menu_words(clause).split()
        flags.extend(q for q in _PROTEINS if q in words)
        if not flags or len(marks) > 4:
            return s.tr(
                "Уточните пожелания каждого гостя. Я могу подобрать отдельные блюда для 2–4 гостей.",
                "Әр қонақтың қалауын нақтылаңыз. 2–4 адамға жеке тағам таңдай аламын.",
            )
        result.append(("guest/" + "/".join(flags), 1))
    if re.search(r"\b(?:сусын\w*|напит\w*)\b", z) and not re.search(
        r"\b(?:без напит\w*|сусынсыз|сусын\w* (?:керек емес|кажет емес))\b", z
    ):
        result.append(("напиток", len(marks)))
    return result


def guest_count(parts):
    return sum(n for term, n in parts if term.startswith("guest/"))


def matches_guest(d, term):
    if not main_course(d) or (d.weight_g or 0) < 250:
        return False
    flags = term.split("/")[1:]
    if "meatless" in flags:
        # Select known vegetable or cheese fillings. Missing protein tags alone
        # are insufficient evidence, and the menu cannot rule out hidden stock.
        title = norm(d.name)
        if not re.search(
            r"маргарит|пиде.*сыр|манты с тыкв|овощн\w* (?:пицц|паст)|омлет с (?:сыр|гриб)",
            title,
        ):
            return False
        if (
            not d.description
            or hints(d)
            or re.search(
                r"мяс|фарш|бульон|колбас|ветчин|сосиск|бекон|пепперони|салями|ростбиф|индейк|утк[аиу]|куриц|говяд|рыб",
                norm(
                    d.name
                    + " "
                    + d.description
                    + " "
                    + d.composition
                    + " "
                    + d.main_protein_auto
                ),
            )
        ):
            return False
    if "hot" in flags:
        if d.spiciness != "острое":
            return False
    elif (
        d.spiciness != "неострое"
        or d.spicy
        or re.search("острым пер|пикант|остринк", d.spiciness_note)
    ):
        return False
    if "hearty" in flags and d.weight_g < 400:
        return False
    return all(hints(d) == [f] for f in flags if f in _PROTEINS)


def meal_parts(s, words, guests):
    """Read group counts separately from prices and total headcount."""
    protein_pattern = r"(?:" + "|".join(_PROTEINS) + r")"
    after = re.fullmatch(
        r"(?:мне |нам )?("
        + protein_pattern
        + r") на (\d+) (?:и )?("
        + protein_pattern
        + r") на (\d+)(?: до \d+(?: тенге)?)?",
        words,
    )
    if after and after[1] != after[3]:
        return [(after[1], int(after[2])), (after[3], int(after[4]))]
    words = re.sub(
        r"\b(?:на|для|нас|биз)\s+\d+(?!\d)(?: (?:человек\w*|гост\w*|адам\w*))?\b",
        " ",
        words,
    )
    words = re.sub(r"\b\d+ (?:тенге\w*|тг|адамбыз|человек\w*|гост\w*)\b", " ", words)
    words = re.sub(r"\b(?:до|бюджет|за|лимит) \d+\b", " ", words)
    words = re.sub(
        r"\b(?:втор(?:ое|ого|ому|ые)(?: блюд\w*)?|негизги (?:тагам\w*|ас)|екинши тагам)\b",
        "второе",
        words,
    )
    words = re.sub(r"\b(?:первое|первого)(?: блюд\w*)?\b", "суп", words)
    roles = re.findall(r"\b(?:суп|второе|напиток|салат)\b", words)
    if "второе" in roles and len(roles) >= 2:
        if re.search(r"\b(?:или|либо|немесе|кроме)\b", words):
            return None
        if len(set(roles)) != len(roles) or re.search(
            r"\b(?:курица|говядина|рыба|пицца|бургер|шай|чай|плов|баранина|десерт)\b",
            words,
        ):
            return s.tr(
                "Уточните названия и количество каждого блюда для обеда.",
                "Түскі асқа әр тағамның атауы мен санын нақтылаңыз.",
            )
        n = guests or 1
        return [
            (
                term,
                int(m[1])
                if (m := re.search(r"\b(\d+) (?:порц\w* )?" + term + r"\b", words))
                else n,
            )
            for term in roles
        ]
    matches = list(re.finditer(r"\b(?:" + "|".join(_PROTEINS) + r")\b", words))
    if len({m[0] for m in matches}) < 2 or not re.search(
        r"\b(?:остальн\w*|калган\w*|хотят|предпочитают|екеуи|ушеуи|\d+)\b", words
    ):
        return None
    if re.search(r"\b(?:или|либо|немесе|кроме|переведи|состав|отлич\w*)\b", words):
        return None
    fail = s.tr(
        "Сколько порций каждого блюда нужно? Укажите отдельно, например «2 порции курицы и 3 порции говядины».",
        "Әр тағамнан қанша порция керек? Мысалы, «2 порция тауық еті және 3 порция сиыр еті».",
    )
    if len(matches) != 2 or re.search(
        r"\b(?:суп|салат|второе|напиток|чай|плов|бургер|пицца|рис|донер|десерт)\b",
        words,
    ):
        return fail
    counts = []
    pos = 0
    aliases = {
        "двум": 2,
        "трем": 3,
        "четверым": 4,
        "пятерым": 5,
        "одному": 1,
        "екеуи": 2,
        "ушеуи": 3,
        "тортеуи": 4,
        "биреуи": 1,
    }
    for m in matches:
        segment = words[pos : m.start()]
        pos = m.end()
        ns = re.findall(r"\b(?:\d+|" + "|".join(aliases) + r")\b", segment)
        if re.search(r"\b(?:остальн\w*|калган\w*)", segment):
            if ns or not guests or not counts:
                return fail
            counts.append(guests - sum(counts))
        elif ns:
            v = ns[-1]
            counts.append(int(v) if v.isdigit() else aliases[v])
        else:
            return fail
    if min(counts) < 1 or sum(counts) > 100 or (guests and sum(counts) != guests):
        return fail
    return [(m[0], n) for m, n in zip(matches, counts)]


def course_match(d, term):
    if term.startswith("guest/"):
        return matches_guest(d, term)
    if term in _PROTEINS:
        return main_course(d) and hints(d) == [term]
    if term == "суп":
        return d.category == "Супы"
    if term == "напиток":
        return d.kind == "drink"
    if term == "салат":
        return d.kind == "salad"
    return term == "второе" and main_course(d)


def meal_set(s, now):
    # Optimize across restaurants, never across disconnected menus.
    diners = guest_count(s.requested)
    pools = [{} for _ in s.requested]
    for d in MENU.values():
        if s.restaurant and d.restaurant != s.restaurant:
            continue
        if (
            d.id in s.skipped
            or conflict(d)
            or "детск" in norm(d.name + " " + d.category)
        ):
            continue
        if not (s.hot and d.kind == "drink") and not mild_ok(d, s):
            continue
        if diners and d.kind == "drink" and not 180 <= (d.volume_ml or 0) <= 500:
            continue
        for (term, n), pool in zip(s.requested, pools):
            if s.cart.get(d.id, 0) + n <= 100 and course_match(d, term):
                pool.setdefault(d.restaurant, []).append(d)
    best = None
    for r in pools[0]:
        if not all(r in pool for pool in pools):
            continue
        # Disjoint categories. Try the cheapest and enough runners-up to skip past sets.
        per_role = min(6, max(1, diners) + len(s.past_sets))
        ordered = [
            sorted(pool[r], key=lambda x: (x.price_kzt, x.id))[:per_role]
            for pool in pools
        ]
        timely = (
            choose(r, now, s.mode, s.target, s.branch if s.restaurant == r else None)[0]
            <= s.target
            if s.target
            else immediate(r, now, s.mode)
        )
        for items in product(*ordered):
            cart = {d.id: n for d, (_, n) in zip(items, s.requested)}
            if len(cart) != len(items) or sorted(cart) in s.past_sets:
                continue
            combined = s.cart.copy()
            for code, n in cart.items():
                combined[code] = combined.get(code, 0) + n
            if len(combined) > 20:
                continue
            cost = totals(s, combined)
            key = (
                bool(s.budget and cost["minimum"] > s.budget),
                not timely,
                cost["minimum"],
                cost["subtotal"],
            )
            if best is None or key < best[0]:
                best = key, cart, cost
    return best[1:] if best else None


def meal_rows(s, cards):
    labels = _PROTEINS | _COURSES
    if guest_count(s.requested):
        rows = []
        for i, ((term, n), card) in enumerate(zip(s.requested, cards), 1):
            if term == "напиток":
                label = s.tr("По напитку каждому", "Әр адамға бір сусын")
            else:
                wishes = ", ".join(s.tr(*_GUEST_LABELS[f]) for f in term.split("/")[1:])
                label = s.tr(f"Гость {i}", f"{i}-қонақ") + " · " + wishes
            name = card["name_kk"] if s.lang == "kk" else card["name"]
            price = money(card["price"] * n)
            rows.append(
                f"{label} — {name}\n{card['id']} · {n} × {card['portion']} · {price}"
            )
        return "\n".join(rows)
    return "\n".join(
        (labels[q] if s.lang == "kk" else q).capitalize()
        + " · "
        + rows_text([card], lang=s.lang)
        for (q, n), card in zip(s.requested, cards)
    )


def exclude_dishes(s, words):
    match = re.search(r"\b(?:кроме|за исключением) (.+)", words)
    if not match:
        return None
    # Never use a negative search term as the nearest positive result.
    tail = re.split(
        r"\b(?:на|до|за|бюджет|не дороже|с доставкой|в пределах|\d+|пожалуйста)\b",
        match[1],
    )[0]
    excluded = re.sub(r"\b(?:и|или|жане|мен|да|еще)\b", " ", tail).split()
    allowed = {
        "пицца",
        "бургер",
        "донер",
        "плов",
        "суп",
        "шаурма",
        "лагман",
        "салат",
        "манты",
        "суши",
        "роллы",
        "паста",
        "кебаб",
        "шашлык",
        "сэндвич",
        "пельмени",
    }
    if not excluded or any(q not in allowed for q in excluded):
        return False
    ids = set()
    for term in excluded:
        ids.update(d.id for d in search(term))
        stem = {
            "пицца": "пицц",
            "роллы": "ролл",
            "пельмени": "пельмен",
            "шаурма": "шаурм",
        }.get(term, term)
        ids.update(
            d.id
            for d in MENU.values()
            if stem in norm(d.name + " " + d.category + " " + d.composition)
        )
    ids.update(d.id for d in MENU.values() if not main_course(d))
    s.skipped = sorted(ids)
    return True


def list_reply(s, now):
    tr = s.tr
    s.offer = {}
    s.choices = []
    s.waiting = ""
    s.extra = ""
    s.query = ""
    if len(s.requested) > 5 or any(not 1 <= n <= 100 for _, n in s.requested):
        return Reply(
            tr(
                "Укажите до пяти блюд, от 1 до 100 порций каждого.",
                "Бес тағамға дейін, әрқайсысынан 1–100 дана көрсетіңіз.",
            )
        )
    structured = (
        bool(guest_count(s.requested))
        or any(q == "второе" for q, n in s.requested)
        or (len(s.requested) > 1 and all(q in _PROTEINS for q, n in s.requested))
    )
    missing = [] if structured else [q for q, n in s.requested if not search(q)]
    if missing:
        return Reply(
            tr("Не нашёл в меню · ", "Мәзірде жоқ · ")
            + ", ".join(missing)[:120]
            + tr(
                ". Уточните название. Ничего не добавлено.",
                ". Атауын нақтылаңыз. Себет өзгерген жоқ.",
            )
        )
    suggestion = meal_set(s, now) if structured else match_list(s, now, s.requested)
    if structured and not suggestion:
        return Reply(
            tr(
                "Не нашёл полный набор в одном ресторане. Измените условия. Корзина не изменилась.",
                "Бір мейрамханадан толық жинақ табылмады. Шарттарды өзгертіңіз. Себет өзгерген жоқ.",
            )
        )
    if not suggestion and not s.target and not structured:
        # Match all items on the same menu for pre-order if only some kitchens are open.
        preorder = s.model_copy(
            update={"target": now + timedelta(minutes=DEL["min_minutes"])}
        )
        suggestion = match_list(preorder, now, s.requested)
    if not suggestion:
        # Show separate matches instead of silently substituting or splitting an order.
        separate = []
        for term, n in s.requested:
            found = candidates(s, now, term)
            if found:
                d = found[0]
                separate.append(
                    d.restaurant + " · " + rows_text([d.card(n)], lang=s.lang)
                )
        details = (
            (
                "\n"
                + tr("По отдельности в меню есть", "Мәзірде бөлек бар")
                + "\n"
                + "\n".join(separate)
            )
            if separate
            else ""
        )
        return Reply(
            tr(
                "Не нашёл все позиции в одном ресторане с этими условиями. Измените набор или выберите блюда по отдельности.",
                "Бір мейрамханадан осы шарттарға сай барлық тағамды таба алмадым. Жинақты өзгертіңіз немесе бөлек таңдаңыз.",
            )
            + details
        )
    cart, cost = suggestion
    r = MENU[next(iter(cart))].restaurant
    cards = [MENU[k].card(v) for k, v in cart.items()]
    text = (
        r
        + "\n"
        + (meal_rows(s, cards) if structured else rows_text(cards, lang=s.lang))
        + "\n"
    )
    if structured and not guest_count(s.requested):
        text += (
            tr(
                "Подбор по названиям и описаниям меню.",
                "Мәзірдегі атаулар мен сипаттамалар бойынша таңдадым.",
            )
            + food_note(s)
            + "\n"
        )
    if any("meatless" in q for q, _ in s.requested):
        text += tr(
            "Полный состав неизвестен. Уточните у оператора, есть ли мясной бульон или жир.\n",
            "Толық құрамы белгісіз. Ет сорпасы мен мал майы бар-жоғын оператордан нақтылаңыз.\n",
        )
    if s.guests and not guest_count(s.requested):
        text += tr(
            f"Гостей {s.guests}. Количество по каждой позиции указано выше.\n",
            f"{s.guests} адам. Әр тағамның саны жоғарыда көрсетілген.\n",
        )
    if s.cart:
        text += tr("Вместе с корзиной\n", "Себетпен бірге\n")
    text += pricing(s, cost) + slot_note(s, r, now)
    if s.budget and cost["minimum"] > s.budget:
        diff = money(cost["minimum"] - s.budget)
        return Reply(
            tr("Не хватает ", "Жетіспейтін сома ")
            + diff
            + ".\n"
            + text
            + tr(
                "\nИзмените лимит или состав. В корзину ничего не добавил.",
                "\nШекті немесе жинақты өзгертіңіз. Себетке қоспадым.",
            ),
            buttons=[
                [
                    tr("Снять лимит", "Шекті алып тастау"),
                    tr("Без лимита", "Шекті алып таста"),
                ]
            ]
            if structured
            else [],
            events=[("blocked", "budget")],
        )
    s.offer = cart
    return Reply(
        text
        + tr(
            "\nДобавить весь набор? Напишите «Добавь набор».",
            "\nЖинақты себетке қосайын ба? «Жинақты қос» деп жазыңыз.",
        ),
        cards,
        [[tr("Добавить набор", "Жинақты қосу"), "/bundle"]],
        events=[("search", "набор")],
    )


def favorite_action(s, z, now):
    tr = s.tr
    if z in (
        "очистить избранное",
        "очистить любимые",
        "тандаулыларды тазалау",
        "clearfavorites",
    ):
        s.favorites = []
        return Reply(tr("Избранное очищено.", "Таңдаулылар тазаланды."))
    match = re.fullmatch(
        r"(запомни|в избранное|добавь в избранное|тандаулыга кос|сакта|fav|удали из избранного|unfav) (mk\d{3,6})",
        z,
    )
    if match:
        k = match[2].upper()
        if k not in MENU:
            return Reply(tr("Нет такой позиции.", "Мұндай тағам жоқ."))
        d = MENU[k]
        s.favorites = [i for i in s.favorites if i != k]
        if match[1] in ("удали из избранного", "unfav"):
            return Reply(tr("Убрано из избранного.", "Таңдаулылардан өшірілді."))
        s.favorites = [k, *s.favorites[:9]]
        return Reply(
            tr("В избранном · ", "Таңдаулы · ")
            + display_name(d.card(), s.lang)
            + tr(
                ". Сохранено в этом чате. Команда «Очистить избранное».",
                ". Осы чатта сақталды. Өшіру үшін «Таңдаулыларды тазалау» деп жазыңыз.",
            ),
            buttons=[[tr("Избранное", "Таңдаулылар"), "/favorites"]],
        )
    if z not in ("избранное", "мои любимые", "тандаулылар", "favorites"):
        return None
    if not s.favorites:
        return Reply(
            tr(
                "Пока пусто. Нажми ☆ у блюда или напиши «Запомни MK007».",
                "Әзірше бос. Тағамның жанындағы ☆ белгісін басыңыз немесе «Сақта MK007» деп жазыңыз.",
            )
        )
    items = [
        MENU[k].card()
        for k in s.favorites
        if k in MENU
        and mild_ok(MENU[k], s)
        and (not s.budget or totals(s, {k: 1})["minimum"] <= s.budget)
    ]
    if not items:
        return Reply(
            tr(
                "Избранное недоступно при текущих условиях.",
                "Қазіргі шарттарға сай таңдаулы тағам жоқ.",
            )
        )
    return Reply(
        tr("Избранное", "Таңдаулылар")
        + "\n"
        + "\n".join(
            i["restaurant"] + " · " + rows_text([i], lang=s.lang) for i in items
        )
        + tr("\nНапиши «Добавь» и ID.", "\n«Қос» және ID нөмірін жазыңыз."),
        items,
        [[tr("Очистить избранное", "Таңдаулыларды тазалау"), "/clearfavorites"]],
    )


def _dish_heads(q):
    return list(
        dict.fromkeys(
            w
            for w in food_query(q).split()
            if w in DISH_TYPES or w in {"рис", "дурум", "стейк", "пиде"}
        )
    )


def _food_label(word, lang):
    return PAIRS.get(word, (word, word))[lang == "kk"]


_PROTEIN_WORD = "(?:" + "|".join(PROTEIN_FAMILY) + ")"
_DISH_WORD = "(?:" + "|".join(sorted(DISH_TYPES)) + ")"
_REJECTED = re.compile(
    rf"\b(?:не (?:хочу |надо |нужен |нужна |люблю |нравится |предлагай(?:те)? )?|вместо )(?:{_DISH_WORD} )?(?:из |с |со )?({_PROTEIN_WORD})\b"
    rf"|\b({_PROTEIN_WORD}) (?:емес|керек емес|унам\w*|не хочу|не надо|не люблю)\b"
)


def _refine_food(s, q, words):
    """Resolve a correction once, before deciding whether this is a list."""
    rejected = {a or b for a, b in _REJECTED.findall(words)}
    if rejected:
        positive = set(protein_terms(q)) - rejected
        if len(positive) != 1:
            return "", True
        q = " ".join(
            dict.fromkeys(
                w
                for w in food_query(q).split()
                if w not in rejected
                and w
                not in {
                    "вместо",
                    "нет",
                    "но",
                    "люблю",
                    "нравится",
                    "жок",
                    "емес",
                    "унайды",
                    "дурысы",
                    "лучше",
                    "имел",
                    "виду",
                    "говорил",
                    "говорила",
                }
            )
        )
    previous = _dish_heads(s.query)
    if (
        len(previous) == 1
        and not s.requested
        and not s.cart
        and (
            s.choices
            or s.offer
            or s.waiting == "protein"
            or re.search(r"\b(?:из|со|с|ше|именно|только)\b", words)
            or rejected
        )
    ):
        # «А из баранины?» carries the dish and quantity across turns.
        tail = re.sub(
            r"^(?:нет |лучше |теперь |жок |давай |говорил |просил |верни )+", "", q
        )
        if tail in DETAILS and re.search(r"^(?:а |ал )?(?:с |со |из )", words):
            return previous[0] + " " + tail, True
        if tail in PROTEIN_FAMILY and not re.search(
            r"\b(?:блюд\w*|друг\w*|тагам\w*|баска|добав\w*|беру|закаж\w*|кос)\b", words
        ):
            return previous[0] + " " + tail, True
    return q, bool(rejected)


def _food_parts(parts, q):
    # «Пицца с курицей и грибами» is one dish when the whole name matches.
    if len(parts) < 2:
        return parts
    heads = _dish_heads(q)
    if (
        heads
        and all(n == 1 for _, n in parts)
        and (
            any(sorted(tokens(q)) == sorted(tokens(d.name)) for d in search(q))
            or (heads[0] == "рис" and len(tokens(q)) == 2 and search(q))
            or (len(parts) == 2 and parts[-1][0] in DETAILS and search(q))
        )
    ):
        return []
    # «Шашлык из баранины и из курицы» shares one noun across both items.
    if len(heads) == 1 and all(len(protein_terms(part)) == 1 for part, _ in parts):
        return [
            (heads[0] + " " + part if part in PROTEIN_FAMILY else part, n)
            for part, n in parts
        ]
    return parts


def _missing_food(s, q, events):
    # Never silently switch meat, including when a particular combination is
    # sold out. Offer a new search only after the guest chooses to broaden it.
    kinds = _dish_heads(q)
    proteins = protein_terms(q)
    msg = s.tr(
        "Точного совпадения в меню нет. Уточните блюдо или спросите оператора о составе.",
        "Мәзірде дәл сәйкестік жоқ. Тағамды нақтылаңыз немесе құрамын оператордан сұраңыз.",
    )
    buttons = []
    if len(kinds) == 1 and len(proteins) == 1:
        kind, meat = kinds[0], proteins[0]
        label = _food_label(meat, s.lang)
        title = _food_label(kind, s.lang)
        msg = s.tr(
            f"По запросу «{title} + {label}» нет точного совпадения со всеми пожеланиями. Для поиска других блюд напишите «{label}».",
            f"«{title} + {label}» сұранысына толық сай нұсқа табылмады. Басқа тағамдарды көру үшін «{label}» деп жазыңыз.",
        )
        buttons.append([s.tr("Другие блюда", "Басқа тағамдар"), label])
    buttons.append(["Оператор", "Оператор"])
    return Reply(msg, buttons=buttons, events=events)


def recommend(s, q, now, group=False, info=False, ai_ok=False):
    tr = s.tr
    prefix = ""
    s.extra = ""
    if q:
        for d in search(q):
            if conflict(d) and (
                q.upper() == d.id
                or norm(q) == norm(d.name_kk)
                or tokens(q) == tokens(d.name)
            ):
                return clarify(s, d)
    s.offer = {}
    s.choices = []
    selection = candidates(s, now, q)
    events = [("search", q[:60] if q else s.mood or "подбор")]
    if not selection and q and search(q):
        return Reply(
            tr(
                "Для этого блюда не могу подтвердить нужную остроту. Спросить оператора?",
                "Бұл тағамның ащылығын нақтылай алмаймын. Оператордан сұрайсыз ба?",
            ),
            buttons=[[tr("Оператор", "Оператор"), "Оператор"]],
            events=events,
        )
    if not selection and q:
        events.append(("missing", q[:60]))
        if keep_ingredients(q):
            return _missing_food(s, q, events)
        prefix = tr(
            "Точного совпадения в меню восьми ресторанов нет. ",
            "Мәзірде дәл сәйкестік жоқ. ",
        )
        q = related_query(q)
        if not q:
            return Reply(
                prefix
                + tr(
                    "Уточните название блюда или ингредиент.",
                    "Тағамның атауын немесе ингредиентті нақтылаңыз.",
                ),
                events=events,
            )
        selection = candidates(s, now, q)
        prefix += tr("Ближайшая альтернатива.\n", "Ұқсас нұсқа.\n")
        group = False
    if not selection:
        return Reply(
            tr(
                "Нет подходящих позиций. Уточните пожелания.",
                "Сәйкес тағам табылмады. Қалауыңызды нақтылаңыз.",
            ),
            events=events,
        )
    if s.cart and not info and not any(d.restaurant == s.restaurant for d in selection):
        return Reply(
            tr(
                "В ресторане вашей корзины таких позиций нет. Для другого ресторана начните новый заказ. Корзина сохранена.",
                "Себеттегі мейрамханада мұндай тағам жоқ. Басқа мейрамхана үшін жаңа тапсырыс бастаңыз. Себет сақталды.",
            )
        )
    if s.restaurant and selection[0].restaurant != s.restaurant:
        prefix += s.restaurant + tr(
            " — здесь совпадений нет. Есть в другом ресторане группы.\n",
            " — мұнда табылмады. Топтың басқа мейрамханасында бар.\n",
        )
    items = []
    buttons = []
    tail = ""
    if group:
        cart, nearest = bundles(s, now, q)
        if cart:
            s.offer = cart
            items = [MENU[k].card(v) for k, v in cart.items()]
            cost = totals(s, cart)
            n = s.guests or 1
            tail = (
                "\n"
                + pricing(s, cost)
                + tr(
                    f"\nГостей {n} · в среднем за блюда ≈ ",
                    f"\n{n} адам · тағамға орташа ≈ ",
                )
                + money((cost["subtotal"] + n // 2) // n)
                + tr(
                    " на человека. Хватит ли всем, уточнит оператор.",
                    " адам басына. Порция мөлшерін оператордан нақтылаңыз.",
                )
            )
            buttons = [[tr("Добавить набор", "Жинақты қосу"), "/bundle"]]
            tail += tr("\nНапишите «Добавь набор».", "\n«Жинақты қос» деп жазыңыз.")
    else:
        seen = set()
        qty = s.choice_qty if not info else 1

        def price_after_adding(d):
            cart = {} if info else s.cart.copy()
            cart[d.id] = cart.get(d.id, 0) + qty
            return totals(s, cart)["minimum"]

        if s.cart and not info:
            selection = [
                d
                for d in selection
                if (len(s.cart) < 20 or d.id in s.cart)
                and s.cart.get(d.id, 0) + qty <= 100
            ]
            if not selection:
                return Reply(
                    tr(
                        "Проверьте количество и число позиций в корзине.",
                        "Себеттегі сан мен тағам түрлерін тексеріңіз.",
                    )
                )
        # Keep a hearty match first and also show an affordable option when
        # portion size would otherwise fill the page with one restaurant.
        proteins = protein_terms(q)
        if s.mood == "hearty" and len(proteins) == 1 and not (s.low_first or info):
            cheapest = min(selection, key=price_after_adding)
            if len(selection) > 2 and cheapest not in selection[:2]:
                selection.remove(cheapest)
                selection.insert(1, cheapest)
        for d in selection:
            if not info and s.budget and price_after_adding(d) > s.budget:
                continue
            if len(seen) >= 2 and d.restaurant not in seen:
                continue
            if (d.restaurant, d.name, d.price_kzt) in [
                (i["restaurant"], i["name"], i["price"]) for i in items
            ]:
                continue
            items.append(d.card(qty))
            seen.add(d.restaurant)
            if len(items) >= 3:
                break
        if not items:
            d = min(selection, key=price_after_adding)
            nearest = (price_after_adding(d), {d.id: qty})
            if s.cart:
                prefix += tr("С учётом корзины. ", "Себетті қосқанда. ")
        else:
            # Keep each restaurant's options together in chat and in the numbered list.
            first = items[0]["restaurant"]
            items.sort(key=lambda i: i["restaurant"] != first)
            s.choices = [i["id"] for i in items]
            tail = tr(
                "\nНапиши номер варианта или «Добавь» и ID.",
                "\nНұсқа нөмірін немесе «Қос» және ID жазыңыз.",
            )
    if not items:
        if nearest is None:
            return Reply(tr("Не нашёл подходящий набор.", "Сәйкес жинақ табылмады."))
        amount, other = nearest
        r = MENU[next(iter(other))].restaurant
        return Reply(
            prefix
            + tr(
                "Бюджета не хватает. Самый доступный вариант в этой подборке — от ",
                "Бюджет жетпейді. Осы таңдаудағы ең арзан нұсқа ",
            )
            + money(amount)
            + f" · {r}\n"
            + rows_text([MENU[k].card(v) for k, v in other.items()], lang=s.lang)
            + slot_note(s, r, now)
            + tr("\nВ корзину ничего не добавил.", "\nСебетке ештеңе қоспадым."),
            events=events + [("blocked", "budget")],
        )
    if group and s.mood == "office":
        prefix += tr(
            "Для обеда выбрал основное блюдо каждому в одном ресторане.\n",
            "Түскі асқа бір мейрамханадан әр адамға негізгі тағам таңдадым.\n",
        )
    elif group and s.guests and s.guests > 1:
        prefix += tr("Заказ на всех из одной кухни. ", "Барлығына бір асүйден. ")
    elif group and s.budget:
        prefix += tr(
            "Подобрал набор в пределах бюджета. ", "Бюджетке сай жинақ таңдадым. "
        )
    if not group and s.budget and not q:
        prefix += tr(
            f"Блюда до {money(s.budget)}.\n",
            f"{money(s.budget)}-ге дейінгі тағамдар.\n",
        )
    requested_protein = protein_terms(q)
    focused = len(requested_protein) == 1 and not group and not info
    if focused:
        label = _food_label(requested_protein[0], s.lang)
        if s.mood == "hearty" and not s.low_first and items[0]["portion"]:
            first = items[0]
            price = money(first["price"] * first["qty"])
            prefix += tr(
                f"Советую «{first['name']}» из {first['restaurant']}. {first['qty']} × {first['portion']} — {price}.\n",
                f"{first['restaurant']} мейрамханасынан «{first['name_kk']}» ұсынамын. {first['qty']} × {first['portion']} — {price}.\n",
            )
        if any(not protein_terms(i["name"]) for i in items):
            prefix += tr(
                f"По составу из меню — {label}.\n",
                f"Мәзір сипаттамасында «{label}» көрсетілген.\n",
            )
    plan = ai.phrasing(s, items) if ai_ok else None
    if plan:
        prefix += plan[0] + ".\n"
    parts = []
    last = None
    for idx, i in enumerate(items, 1):
        r = i["restaurant"]
        if last != r:
            cuisine = (
                REST[r]["cuisine"]
                if s.lang == "ru"
                else [
                    "түрік фастфуды",
                    "паназиялық ас",
                    "халал фастфуд",
                    "кафе-наубайхана",
                    "шығыс асханасы",
                    "отбасылық мейрамхана",
                    "қазақ асханасы",
                    "еуропалық ас пен кофе",
                ][list(REST).index(r)]
            )
            why = (
                tr("Подходит по кухне", "Асхана түрі сәйкес")
                if s.cuisine and s.cuisine in norm(REST[r]["cuisine"])
                else tr("Здесь есть подходящие блюда", "Мұнда сәйкес тағам бар")
                if q
                else tr("Мой выбор", "Таңдауым")
            )
            parts.append(
                (r if focused else why + " · " + r + " (" + cuisine + ")")
                + slot_note(s, r, now)
            )
            last = r
        parts.append(("" if group else str(idx) + ". ") + rows_text([i], lang=s.lang))
        d = MENU[i["id"]]
        if info:
            if d.composition:
                parts.append(
                    tr(
                        "В набор входит (полный состав не указан) · ",
                        "Жинақта бар (толық құрам көрсетілмеген) · ",
                    )
                    + d.composition
                )
            elif d.description:
                parts.append(
                    tr(
                        "Описание из меню, полный состав не указан · ",
                        "Мәзір сипаттамасы, толық құрам көрсетілмеген · ",
                    )
                    + d.description
                )
            else:
                parts.append(tr("Состав не указан.", "Құрамы көрсетілмеген."))
            parts.append(heat_note(d, s.lang == "kk"))
        elif not s.hot and (
            d.spicy
            or d.spiciness_note
            and ("пер" in d.spiciness_note or "пикант" in d.spiciness_note)
        ):
            note = heat_note(d, s.lang == "kk")
            if focused and len(items) > 1:
                note = tr(f"Вариант {idx}. ", f"{idx}-нұсқа. ") + note
            parts.append(note)
    if not group and not info and s.choices:
        buttons = [
            [
                tr("Подешевле", "Арзанырақ"),
                "Подешевле" if s.lang == "ru" else "Арзанырақ",
            ],
            [tr("Ещё варианты", "Басқа нұсқалар"), "/more"],
        ]
    if plan and plan[1] == "details":
        tail += tr(
            "\nДля состава отправьте «Состав» и ID.",
            "\nҚұрамын білу үшін «Құрамы» және ID жіберіңіз.",
        )
    return Reply(
        prefix + "\n".join(parts) + tail + ("" if info else food_note(s)),
        items,
        buttons,
        events,
    )


CONFIRM_ORDER = (
    "подтверждаю",
    "подтверди заказ",
    "подтвердить заказ",
    "подтвердить",
    "растаймын",
    "растау",
    "тапсырысты растаймын",
    "confirm",
)


FLOW = {
    "mode",
    "branch",
    "zone",
    "address",
    "time",
    "pay",
    "comment",
    "review",
    "checkout",
}


def reset(s):
    lang = s.lang
    s.__dict__.update(
        State(lang=lang, favorites=s.favorites, voice_mode=s.voice_mode).__dict__
    )


def previous_details(s, z):
    """Answer a follow-up about the last selection without changing it."""
    if z in TITLES:
        return None
    tr = s.tr
    options = list(s.choices or s.offer or s.cart)
    words = {
        "первого": 1,
        "первой": 1,
        "первый": 1,
        "биринши": 1,
        "бириншиси": 1,
        "бириншисинин": 1,
        "второго": 2,
        "второй": 2,
        "екинши": 2,
        "екиншиси": 2,
        "екиншисинин": 2,
        "третьего": 3,
        "третьей": 3,
        "третий": 3,
        "ушинши": 3,
        "ушиншиси": 3,
        "ушиншисинин": 3,
    }
    details = re.fullmatch(
        r"(?:(?:а|ал|покажи|расскажи|у|вариант|варианта|оннын|онын|блюда|про|\d{1,2}|"
        + "|".join(words)
        + r") )*(?:что (?:туда )?входит(?: в состав)?|что (?:там|внутри|в (?:нем|ней|составе))|из чего состоит|состав|ингредиенты|описание|курамы(?:нда не бар| кандай)?|ишинде не бар|неден жасалган|сипаттамасы|цена|сколько стоит|багасы(?: канша)?|канша турады)(?: (?:у|для|блюда|вариант|варианта|\d{1,2}|"
        + "|".join(words)
        + r"))*",
        z,
    )
    if not details:
        return None
    idx = next(
        (
            int(w) if w.isdecimal() else words[w]
            for w in z.split()
            if w.isdecimal() or w in words
        ),
        None,
    )
    if not options or (idx is not None and not 1 <= idx <= len(options)):
        return Reply(
            tr(
                "Укажите название блюда или его код из меню, например «Состав MK007».",
                "Тағамның атауын немесе мәзірдегі кодын жазыңыз, мысалы «MK007 құрамы».",
            )
        )
    lines = []
    for n, k in enumerate(options, 1):
        if idx is not None and n != idx:
            continue
        d = MENU[k]
        lines.append(
            str(n)
            + ". "
            + rows_text(
                [d.card(s.choice_qty if s.choices else (s.offer or s.cart).get(k, 1))],
                lang=s.lang,
            )
        )
        if not re.search(r"цена|стоит|багасы|турады", z):
            lines.append(
                d.composition
                or d.description
                or tr("Нет описания.", "Сипаттамасы жоқ.")
            )
    if not re.search(r"цена|стоит|багасы|турады", z):
        lines.append(
            tr(
                "Полный состав не указан. Соусы и специи могут быть не перечислены. При аллергии нужна проверка кухни.",
                "Толық құрам көрсетілмеген. Тұздықтар мен дәмдеуіштер тізімде болмауы мүмкін. Аллергия болса, асүйден нақтылау керек.",
            )
        )
    return Reply("\n".join(lines))


def replace_item(s, z, now):
    """A named replacement must resolve to one item on both sides."""
    tr = s.tr
    match = re.fullmatch(r"(?:замени(?:те)?|поменяй(?:те)?) (.+?) на (.+)", z)
    if not match:
        match = re.fullmatch(r"(.+?) (.+?) (?:ауыстыр|ауыстырыныз|алмастыр)", z)
    if not match:
        return None
    old, new = map(query_of, match.groups())
    if new == "шайга":
        new = "чай"
    if not old or not new:
        return Reply(
            tr(
                "Уточните названия или коды двух позиций.",
                "Екі тағамның атауын немесе кодын нақтылаңыз.",
            )
        )
    unclear = Reply(
        tr(
            "Уточните замену по кодам, например «Замени MK007 на MK008». Корзина не изменилась.",
            "Кодтарды көрсетіңіз, мысалы «MK007 MK008 ауыстыр». Себет өзгерген жоқ.",
        )
    )
    if any(w.isdigit() for w in z.split()):
        return unclear
    if not s.cart and s.requested:
        targets = [i for i, (q, qty) in enumerate(s.requested) if q == old]
        if len(targets) != 1:
            return unclear
        i = targets[0]
        parts = s.requested.copy()
        parts[i] = (new, parts[i][1])
        draft = s.model_copy(
            update={"requested": parts, "past_sets": [], "skipped": []}
        )
        if not match_list(draft, now, parts):
            return unclear
        s.requested = parts
        s.past_sets = []
        s.skipped = []
        return list_reply(s, now)
    if not s.cart:
        return basket(s)
    ids = [d.id for d in search(old) if d.id in s.cart]
    if len(ids) != 1:
        return unclear
    options = [d for d in search(new) if d.restaurant == s.restaurant]
    if not options:
        return Reply(
            tr(
                "В этом ресторане замены нет. Корзина не изменилась.",
                "Бұл мейрамханада ауыстыратын тағам жоқ. Себет өзгерген жоқ.",
            )
        )
    exact = [
        d
        for d in options
        if norm(d.name) == norm(new)
        or norm(d.name_kk) == norm(new)
        or d.id == new.upper()
    ]
    if exact:
        options = exact
    if len(options) > 1:
        return Reply(
            unclear.text
            + "\n"
            + rows_text([d.card() for d in options[:4]], lang=s.lang)
        )
    item = options[0]
    if item.id == ids[0]:
        return basket(s)
    cart = s.cart.copy()
    n = cart.pop(ids[0])
    cart[item.id] = cart.get(item.id, 0) + n
    return change(s, cart)


def edit_cart(s, z, now):
    tr = s.tr
    if z in (
        "отмени последний шаг",
        "отмени последнее действие",
        "верни как было",
        "вернуть как было",
        "шаг назад",
        "артка кайтар",
        "сонгы арекетти кайтар",
        "undo",
    ):
        if s.previous_cart is None:
            return Reply(
                tr("Нет предыдущего изменения корзины.", "Себетте алдыңғы өзгеріс жоқ.")
            )
        previous = s.previous_cart.copy()
        result = change(s, previous)
        if s.cart == previous:
            s.previous_cart = None
        return result
    if re.search(r"замени|поменяй|ауыстыр|алмастыр", z):
        result = replace_item(s, z, now)
        if result:
            return result
    codes = re.findall(r"\bmk\d+\b", z)
    if len(codes) > 1:
        if re.fullmatch(
            r"(?:добавь|добавить|закажи|кос) mk\d{3,6}(?:(?: и| жане| мен)? mk\d{3,6})+",
            z,
        ):
            if len(set(codes)) == len(codes):
                return add(s, {k.upper(): 1 for k in codes})
        return Reply(
            tr(
                "Укажите по одному коду и количеству или отправьте «Добавь MK007 и MK044». Корзина не изменилась.",
                "Әр код пен санды бөлек жазыңыз немесе «Қос MK007 және MK044» деп жіберіңіз. Себет өзгерген жоқ.",
            )
        )
    if not s.cart:
        return None
    if re.fullmatch(
        r"(?:убери|удали|минус|алып таста) \d+(?: шт\w*| порц\w*)?", numbered(z)
    ):
        if len(s.cart) != 1:
            return Reply(
                tr("Уточните, какую позицию убрать.", "Қай тағамды алып тастайын?")
            )
        k = next(iter(s.cart))
        n = int(re.search(r"\d+", numbered(z))[0])
        if not 1 <= n <= s.cart[k]:
            return Reply(
                tr("Проверьте количество в корзине.", "Себеттегі санды тексеріңіз.")
            )
        return change(s, {k: s.cart[k] - n} if s.cart[k] > n else {})
    m = re.fullmatch(
        r"(?:сделай|измени|поменяй|оставь) (.+?) (?:на )?(\d+)(?: шт\w*| порц\w*)?",
        numbered(z),
    )
    if m and m[1] not in ("на", "количество", "количество на") and not codes:
        ids = [d.id for d in search(query_of(m[1])) if d.id in s.cart]
        if len(ids) != 1:
            return Reply(
                tr(
                    "Укажите код из корзины и количество.",
                    "Себеттегі код пен санды жазыңыз.",
                )
            )
        return change(s, {**s.cart, ids[0]: int(m[2])})
    return None


def order_questions(s, z, now):
    """Answer information requests without triggering checkout or changing an order."""
    tr = s.tr
    if re.search(
        r"\b(?:почему|зачем) .*?(?:предлага|выбра|рекоменду)|объясни (?:свой )?выбор|неге .*усын",
        z,
    ):
        ids = list(s.offer or s.choices or s.cart)
        if not ids:
            return Reply(
                tr(
                    "Сначала выберите блюдо или попросите подбор. Тогда объясню выбор.",
                    "Алдымен тағам таңдаңыз немесе ұсыныс сұраңыз.",
                )
            )
        d = MENU[ids[0]]
        rows = [
            display_name(d.card(), s.lang)
            + " · "
            + money(d.price_kzt)
            + " · "
            + d.restaurant
        ]
        if s.query:
            rows.append(tr("Запрос · ", "Сұрау · ") + s.query)
        if s.offer:
            rows.extend(
                [
                    tr(
                        "Все позиции из одного ресторана.", "Барлығы бір мейрамханадан."
                    ),
                    pricing(s, totals(s, s.offer)),
                ]
            )
        elif s.budget:
            rows.append(tr("Лимит · ", "Шек · ") + money(s.budget))
        if s.low_first:
            rows.append(
                tr(
                    "Сначала показаны более дешёвые варианты.",
                    "Алдымен арзан нұсқалар көрсетілді.",
                )
            )
        rows.append(
            tr(
                "По графику можно заказать сейчас.",
                "Кесте бойынша қазір тапсырыс беруге болады.",
            )
            if immediate(d.restaurant, now, s.mode) and not s.target
            else slot_note(s, d.restaurant, now)
        )
        return Reply("\n".join(rows) + food_note(s))
    if re.search(r"нет в наличии|недоступные блюда|стоп лист|колда жок тагам", z):
        unavailable = [d for k, d in MENU.base.items() if k not in MENU]
        if not unavailable:
            return Reply(
                tr(
                    "Оператор пока не отметил недоступные позиции. Остатки на кухне уточняйте у оператора.",
                    "Оператор қолжетімсіз тағамдарды белгілемеген. Нақтысын оператордан сұраңыз.",
                )
            )
        return Reply(
            tr("Оператор временно убрал из продажи · ", "Уақытша сатылымда жоқ · ")
            + str(len(unavailable))
            + "\n"
            + "\n".join(
                display_name(d.card(), s.lang) + " · " + d.restaurant
                for d in unavailable[:10]
            )
        )
    if re.search(
        r"(?:из|с) (?:двух|трех|нескольких|разных|[2-9]) ресторан\w*", z
    ) and re.search("одновременно|заказать|один заказ|одном заказе", z):
        return Reply(
            tr(
                "В один заказ входят блюда одного ресторана. Для каждого следующего ресторана оформите отдельную заявку. Доставка считается отдельно.",
                "Бір тапсырыс бір мейрамханадан беріледі. Әр мейрамханаға бөлек тапсырыс беріңіз. Жеткізу бөлек есептеледі.",
            )
        )
    if re.search(r"отмен\w* .*подтвержден|подтвержден\w* .*отмен", z):
        if s.last:
            return Reply(
                tr(
                    "Для отмены подтверждённой заявки обращаюсь к оператору. Дождитесь ответа.",
                    "Расталған тапсырысты тоқтату үшін операторға сұрау жібердім. Жауапты күтіңіз.",
                ),
                action="help",
                subject=s.last + " · " + z[:250],
            )
        return Reply(
            tr(
                "Не вижу отправленной заявки в этом чате. Подтверждённый заказ может отменить оператор. Напишите ему номер заказа.",
                "Бұл чатта жіберілген өтінім жоқ. Расталған тапсырысты тоқтату үшін операторға нөмірін жазыңыз.",
            )
        )
    if re.search("если .*закроется|успеете ли до закрытия|жабылып калса", z):
        answer = tr(
            "На приготовление нужно минимум 60 минут. Если до закрытия меньше, предложу время следующей смены. По уже принятому заказу уточните у оператора.",
            "Кемінде 60 минут қажет. Жабылғанға дейін уақыт жетпесе, келесі ауысымды ұсынамын. Қабылданған тапсырысты оператордан нақтылаңыз.",
        )
        if s.restaurant:
            answer += slot_note(s, s.restaurant, now)
        return Reply(answer)
    if re.fullmatch(
        r"(?:ал |а )?(?:сусын ше|сусындар ше|что с напитками|напитки|напиток|а напитки есть|что насчет напитков)",
        z,
    ) and (s.offer or s.cart):
        base = s.offer or s.cart
        drinks = [MENU[k].card(n) for k, n in base.items() if MENU[k].kind == "drink"]
        if drinks:
            return Reply(
                tr("Уже в составе выбранного набора\n", "Таңдалған жинақта бар\n")
                + rows_text(drinks, lang=s.lang)
                + "\n"
                + pricing(s, totals(s, base))
            )
        r = MENU[next(iter(base))].restaurant
        n = s.guests or 1
        choices = sorted(
            (
                d
                for d in MENU.values()
                if d.restaurant == r
                and d.kind == "drink"
                and not conflict(d)
                and (not s.mild or mild_ok(d, s))
            ),
            key=lambda d: d.price_kzt,
        )
        for d in choices:
            combined = {**base, d.id: n}
            if len(combined) > 20:
                break
            cost = totals(s, combined)
            if s.budget and cost["minimum"] > s.budget:
                continue
            return Reply(
                tr("Можно добавить отдельно. ", "Бөлек қосуға болады. ")
                + rows_text([d.card(n)], lang=s.lang)
                + "\n"
                + tr("Вместе с выбранным набором\n", "Таңдалған жинақпен бірге\n")
                + pricing(s, cost)
                + tr("\nСостав пока не менял.", "\nЖинақ өзгерген жоқ.")
            )
        return Reply(
            tr(
                "В этих условиях отдельный напиток не подобрал. Сохранил выбор.",
                "Осы шарттармен бөлек сусын табылмады. Таңдау сақталды.",
            )
        )
    if (
        "доставк" in z
        and re.search(r"сколько|получится|итог|сумма", z)
        and re.search("с доставк", z)
    ):
        n = re.search(r"\b(\d+) (?:одинаков\w* )?порц\w*", numbered(z))
        base = s.cart or s.offer
        if n:
            if not 1 <= int(n[1]) <= 100:
                return Reply("Укажите от 1 до 100 порций.")
            q = query_of(re.sub(r"одинаков\w*|с доставкой", "", z))
            matches = search(q) if q else []
            if len(matches) == 1:
                base = {matches[0].id: int(n[1])}
            elif not q and len(base) == 1:
                base = {next(iter(base)): int(n[1])}
            else:
                return Reply(
                    f"Для расчёта {n[1]} порций укажите название или код блюда и зону доставки (город или пригород)."
                )
        if base:
            rows = []
            for zone in (
                [zone_of(z) or s.zone] if zone_of(z) or s.zone else ["city", "suburb"]
            ):
                draft = s.model_copy(update={"mode": "delivery", "zone": zone})
                rows.append(
                    ("Город" if zone == "city" else "Пригород")
                    + " · "
                    + pricing(draft, totals(draft, base))
                )
            return Reply("\n".join(rows))
    return None


def compare_options(s, words, now):
    tr = s.tr
    if re.search(r"выгодн|сравни", words) and re.search(
        "большой набор|на компанию|комбо", words
    ):
        n = s.guests or 4
        options = [
            d
            for d in MENU.values()
            if (not s.restaurant or d.restaurant == s.restaurant) and mild_ok(d, s)
        ]
        groups = [d for d in options if serves(d) >= n and serves(d) > 1]
        singles = [d for d in options if main_course(d)]
        if not groups or not singles:
            return Reply(
                tr(
                    "В меню нет двух сопоставимых вариантов с указанным числом гостей.",
                    "Мәзірде адам саны көрсетілген екі нұсқа табылмады.",
                )
            )

        def rank(d):
            return (not immediate(d.restaurant, now, s.mode), d.price_kzt)

        a, b = min(singles, key=rank), min(groups, key=rank)
        x, y = n * a.price_kzt, b.price_kzt
        return Reply(
            f"Отдельные порции · {n} шт. · {a.restaurant}\n"
            + rows_text([a.card(n)])
            + slot_note(s, a.restaurant, now)
            + f"\nНабор на компанию · {b.restaurant}\n"
            + rows_text([b.card()])
            + slot_note(s, b.restaurant, now)
            + "\n"
            + (
                ("Отдельные порции" if x < y else "Набор")
                + " дешевле на "
                + money(abs(x - y))
                if x != y
                else "Стоимость одинакова"
            )
            + ". Сравнил цены блюд без доставки. Состав и вес различаются."
        )
    distinct = bool(
        re.search(r"разных ресторан|разных заведени|артурли мейрамхана", words)
        and re.search("дешев|арзан", words)
    )
    extremes = bool(
        re.search("кымбат|дорог", words) and re.search("арзан|дешев", words)
    )
    if not distinct and not extremes:
        return None
    term = next(
        (
            k
            for k in (
                *_PROTEINS,
                "пицца",
                "бургер",
                "донер",
                "суп",
                "плов",
                "чай",
                "салат",
            )
            if k in words.split()
        ),
        "",
    )
    heads = _dish_heads(words)
    if len(heads) == 1 and len(protein_terms(words)) == 1:
        term = heads[0] + " " + protein_terms(words)[0]
    elif not term and len(heads) == 1:
        term = heads[0]
    if not term:
        return Reply(tr("Какое блюдо сравнить?", "Қай тағамды салыстырайын?"))
    pool = [
        d
        for d in search(term)
        if mild_ok(d, s)
        and "детск" not in norm(d.category)
        and (not s.restaurant or s.restaurant == d.restaurant)
        and (not s.budget or d.price_kzt <= s.budget)
    ]
    if term in _PROTEINS:
        pool = [d for d in pool if hints(d) == [term]]
    if term == "пицца":
        pool = [d for d in pool if d.kind == "main" and "пицц" in norm(d.name)]
    pool.sort(key=lambda d: d.price_kzt)
    if not pool:
        return Reply(
            tr("Нет вариантов при этих условиях.", "Бұл шарттарға сай нұсқа жоқ.")
        )
    if extremes:
        chosen = [pool[0]] + ([pool[-1]] if len(pool) > 1 else [])
        labels = [
            tr("Самая низкая цена", "Ең арзан"),
            tr("Самая высокая цена", "Ең қымбат"),
        ]
    else:
        n = re.search(r"\b(\d+) сам", words)
        limit = int(n[1]) if n else 3
        if not 1 <= limit <= 3:
            return Reply(
                tr(
                    "За раз могу сравнить до трёх ресторанов.",
                    "Бір ретте үш мейрамханаға дейін салыстырамын.",
                )
            )
        restaurants = {}
        for dish in pool:
            restaurants.setdefault(dish.restaurant, dish)
        chosen = list(restaurants.values())[:limit]
        labels = [tr("Самое доступное", "Ең арзан")] * len(chosen)
    s.choices = [d.id for d in chosen]
    s.choice_qty = 1
    s.offer = {}
    s.requested = []
    s.past_sets = []
    s.query = term
    s.waiting = s.extra = ""
    s.skipped = []
    cards = [d.card() for d in chosen]
    text = "\n".join(
        f"{i + 1}. {labels[i]} · {d.restaurant}\n"
        + rows_text([cards[i]], lang=s.lang)
        + slot_note(s, d.restaurant, now)
        for i, d in enumerate(chosen)
    )
    return Reply(
        text
        + tr(
            "\nЦена за одну позицию. Выберите номер.",
            "\nБір дананың бағасы. Нөмірін таңдаңыз.",
        ),
        cards,
    )


def spoken_terms(text):
    # Repair only monetary phrases, never a bare numeral or a dish title.
    text = re.sub(
        r"\bон\s+(бір|екі|үш|төрт|бес|алты|жеті|сегіз|тоғыз)(?=\s+мы[ңн])",
        lambda m: numbered(norm(m[0])),
        text,
        flags=re.I,
    )
    text = re.sub(
        r"\b(екеуміз|үшеуміз|төртеуміз|бесеуміз|алтауымыз|жетеуміз)\b",
        lambda m: (
            str(
                [
                    "екеуміз",
                    "үшеуміз",
                    "төртеуміз",
                    "бесеуміз",
                    "алтауымыз",
                    "жетеуміз",
                ].index(m[0].lower())
                + 2
            )
            + " адам"
        ),
        text,
        flags=re.I,
    )
    hours = "первого второго третьего четвертого пятого шестого седьмого восьмого девятого десятого одиннадцатого двенадцатого".split()

    def half(m):
        h = hours.index(norm(m[1]))
        if m[2].lower() in ("дня", "вечера"):
            h += 12
        return f"в {h:02d}:30"

    text = re.sub(
        r"\b(?:на |в |к )?(?:половину|половине|половина) ("
        + "|".join(hours)
        + r") (дня|вечера|утра|ночи)\b",
        half,
        text,
        flags=re.I,
    )

    def hour_kk(m):
        h = int(numbered(norm(m[1])))
        if h < 8 and not re.search("тангы|тунги", norm(text)) or "кешки" in norm(text):
            h += 12
        return f"сағат {h:02d}:00"

    text = re.sub(
        r"\bсағат (бір|екі|үш|төрт|бес|алты|жеті|сегіз|тоғыз)(?:ге|ке|ға|қа)\b",
        hour_kk,
        text,
        flags=re.I,
    )
    return text


def handle(s, text, now, voice=False):
    text = text.strip()
    if card_data(text):
        return Reply(
            s.tr(
                "Не присылайте данные карты. Сообщение не сохранено.",
                "Карта деректерін жібермеңіз. Хабарлама сақталмады.",
            ),
            events=[("blocked", "card")],
        )
    if attack(text):
        return Reply(
            s.tr(
                "Я могу подобрать блюда по ценам меню и оформить только ваш заказ.",
                "Мәзір бағасымен тағам таңдап, тек өз тапсырысыңызды рәсімдей аламын.",
            ),
            events=[("blocked", "policy")],
        )
    z = norm(text)
    if not voice and s.voice:
        v = s.voice
        s.voice = ""
        if z in ("верно", "да", "дурыс", "ия", "иа", "voice"):
            return handle(s, v, now)
        if z in ("нет", "жок", "неверно", "кате", "отмена", "отмени", "неправильно"):
            return Reply(
                s.tr(
                    "Запись отклонил. Повторите или напишите исправление.",
                    "Жазба қабылданбады. Қайталаңыз немесе түзетіп жазыңыз.",
                )
            )
    if z in ("voice", "верно", "дурыс") and not voice:
        return Reply(s.tr("Нет записи для подтверждения.", "Растайтын жазба жоқ."))
    if not voice and z in (
        "голос казакша",
        "голос каз",
        "дауыс казакша",
        "голос русский",
        "дауыс орысша",
        "голос авто",
        "дауыс авто",
    ):
        s.voice_mode = (
            "auto"
            if z.endswith("авто")
            else "ru"
            if z.endswith(("русский", "орысша"))
            else "kk"
        )
        if s.voice_mode in ("ru", "kk"):
            s.lang = s.voice_mode
        return Reply(
            {"auto": "Голос · Авто", "kk": "Дауыс · Қазақша", "ru": "Голос · Русский"}[
                s.voice_mode
            ]
        )
    if not text.startswith("/"):
        if (
            not voice
            and not re.search("аллерг|алерг|анафилак|неперенос", z)
            and z not in ("русский", "по русски", "казакша")
        ):
            translation = translation_request(text, s.query, s.lang)
            if translation is not None:
                return Reply(translation)
        s.lang = language(text, s.lang)
    tr = s.tr
    if voice:
        # Только отдельная явная команда подтверждает уже показанный снимок.
        if z in CONFIRM_ORDER:
            return Reply(
                tr(
                    "Для подтверждения отправьте текст «Подтверждаю».",
                    "Растау үшін «Растаймын» деп жазыңыз.",
                )
            )
        s.voice = text
        return Reply(
            tr("Я услышал «", "Естігенім «")
            + text
            + tr(
                "». Проверьте сумму, количество и блюдо. Напишите «Верно» или пришлите исправленный текст.",
                "». Сома, сан және тағамды тексеріңіз. «Дұрыс» деңіз немесе түзетіп жазыңыз.",
            ),
            buttons=[[tr("Верно", "Дұрыс"), "/voice"]],
        )
    if z in (
        "енди орысша жауап бер",
        "орысша жауап бер",
        "отвечай по русски",
        "перейди на русский",
        "теперь на русском",
    ):
        z = "ru"
    if z in (
        "енди казакша жауап бер",
        "казакша жауап бер",
        "отвечай на казахском",
        "перейди на казахский",
    ):
        z = "kk"
    if z in ("ru", "русский", "по русски", "kk", "казакша", "каз"):
        s.lang = "kk" if z in ("kk", "казакша", "каз") else "ru"
        return (
            checkout(s, now)
            if s.waiting in FLOW
            else Reply(
                tr(
                    "Продолжим по-русски. Чем помочь?",
                    "Қазақша жалғастырайық. Қалай көмектесейін?",
                )
            )
        )
    if z in (
        "новый заказ",
        "новый диалог",
        "жана тапсырыс",
        "new",
        "сначала",
        "очистить корзину",
        "start",
    ):
        reset(s)
        return Reply(
            tr(
                "Начнём заново. Уже отправленные заявки останутся у оператора. Что хотите заказать?",
                "Қайта бастаймыз. Жіберілген өтінімдер операторда қалады. Не таңдаймыз?",
            )
        )
    if z in (
        "отмена оформления",
        "продолжить выбор",
        "вернуться к меню",
        "edit",
        "редактировать",
    ):
        s.review = None
        s.waiting = ""
        return basket(s)
    if z in (
        "cancel",
        "отмени заказ",
        "отменить",
        "отмена",
        "отменить заказ",
        "отмени мой заказ",
        "отменить мой заказ",
        "тапсырыстан бас тарту",
        "тапсырысты токтат",
        "тапсырысты болдырма",
        "бас тарту",
        "тапсырысты болдырмау",
        "болдырмау",
    ):
        if s.last and not s.cart:
            return Reply(action="cancel", subject=s.last)
        reset(s)
        return Reply(
            tr("Черновик отменён. Корзина пуста.", "Тапсырыс тоқтатылды. Себет бос.")
        )
    if z in ("согласен с доставкой", "согласна с доставкой", "жеткизуге келисемин"):
        return Reply(action="fee_ack")
    if (
        z
        in (
            "повтори заказ",
            "повторить заказ",
            "повтори прошлый заказ",
            "как в прошлый раз",
            "тапсырысты кайтала",
            "repeat",
        )
        and not s.restriction
    ):
        return Reply(action="repeat")
    if re.fullmatch(
        r"(?:(?:а |подскажите |скажите |пожалуйста )*(?:статус(?: моего)?(?: заказа)?|покажи статус заказа|мой заказ|где (?:сейчас )?(?:мой )?заказ|что с (?:моим )?заказом|когда (?:будет|привезут) (?:мой )?заказ|заказ готов|где курьер|тапсырыс куйи|тапсырыс(?:ым|тын|ымнын)? (?:кайда|дайын ба|мартебеси|куйи)|тапсырысым кашан дайын болады|курьер кайда|status))",
        z,
    ):
        return Reply(action="status", subject=s.last)
    # Только отдельная явная команда подтверждает уже показанный снимок.
    if z in CONFIRM_ORDER:
        if s.last and not s.cart:
            return Reply(
                tr("Заявка уже отправлена · ", "Өтінім жіберілген · ") + s.last
            )
        if s.waiting != "review" or not s.review:
            return Reply(
                tr(
                    "Сначала оформите корзину и проверьте итог.",
                    "Алдымен себетті рәсімдеп, соманы тексеріңіз.",
                )
            )
        if not valid_review(s, now):
            s.review = None
            s.target = None
            out = checkout(s, now)
            out.text = tr("Данные изменились. ", "Деректер өзгерді. ") + out.text
            out.events.append(("blocked", "stale"))
            return out
        return Reply(action="submit")
    if (
        z
        in (
            "добавь в корзину",
            "в корзину",
            "себетке кос",
            "добавить в корзину",
            "добавь их",
            "добавить",
            "косып жибер",
        )
        and not s.restriction
    ):
        if s.offer:
            return add(s, s.offer)
        if len(s.choices) == 1:
            return add(s, {s.choices[0]: s.choice_qty})
        if s.choices:
            return Reply(
                tr("Выберите номер варианта.", "Нұсқа нөмірін таңдаңыз."),
                buttons=[[str(i), str(i)] for i in range(1, len(s.choices) + 1)],
            )
        return Reply(
            tr(
                "Какое блюдо добавить? Напишите название или код из меню.",
                "Қай тағамды қосайын? Атауын немесе кодын жазыңыз.",
            )
        )
    if z in (
        "покажи итоговую сумму",
        "покажи итог",
        "итоговая стоимость",
        "покажи общую сумму",
        "стоимость заказа",
        "сумма заказа",
        "сколько стоит заказ",
        "сколько стоит мой заказ",
        "итого",
        "сколько всего",
        "сколько с меня",
        "сколько к оплате",
        "сколько платить",
        "итоговая сумма",
        "сколько вышло",
        "сколько получается",
        "тапсырыс куны",
        "барлыгы канша",
        "барлыгы канша болады",
        "канша толеймин",
        "жалпы сомасы",
        "канша болды",
    ):
        if s.cart:
            return basket(s)
        if s.offer:
            return Reply(pricing(s, totals(s, s.offer)))
        if s.last:
            return Reply(action="status", subject=s.last)
        return basket(s)
    if z in (
        "как оплатить",
        "как оплатить заказ",
        "чем платить",
        "как можно оплатить",
        "как у вас с оплатой",
        "как платить",
        "чем можно оплатить",
        "какие способы оплаты",
        "способы оплаты",
        "можно картой",
        "можно оплатить картой",
        "можно каспи",
        "каспи бар ма",
        "картамен толеуге бола ма",
        "калай толеймин",
        "калай толеуге болады",
        "толем турлери",
        "толем адистери",
    ):
        return Reply(
            tr(
                "При получении можно выбрать наличные, карту или Kaspi. Данные карты и коды в чат не отправляйте.",
                "Алу кезінде қолма-қол, картамен немесе Kaspi арқылы төлей аласыз. Карта деректері мен кодтарды чатқа жібермеңіз.",
            )
        )
    if z in (
        "как заказать",
        "как сделать заказ",
        "как оформить заказ",
        "как заказать еду",
        "как это работает",
        "как мне заказать",
        "калай тапсырыс беруге болады",
        "калай тапсырыс беремин",
        "тапсырыс калай беремин",
        "тапсырысты калай беруге болады",
    ):
        return Reply(
            tr(
                "Напишите название блюда или «Меню». Выберите вариант по номеру. В «Корзине» сверьте количество и сумму, затем нажмите «Оформить». Укажите способ получения, время и оплату. После проверки отправьте «Подтверждаю». Заявку примет оператор.",
                "Тағам атауын немесе «Мәзір» деп жазыңыз. Нұсқаны нөмірімен таңдаңыз. «Себетте» саны мен сомасын тексеріп, «Рәсімдеу» түймесін басыңыз. Алу тәсілін, уақытын және төлем түрін көрсетіңіз. Тексеріп, «Растаймын» деп жазыңыз. Өтінімді оператор қабылдайды.",
            )
        )
    if z in (
        "сколько ждать",
        "долго ждать",
        "сколько ждать заказ",
        "сколько по времени",
        "сколько ждать доставку",
        "через сколько привезете",
        "сколько времени займет доставка",
        "канша куту керек",
        "канша кутемин",
        "жеткизу канша уакыт алады",
        "жеткизу канша минут",
    ):
        if s.last and not s.cart:
            return Reply(action="status", subject=s.last)
        return Reply(
            tr(
                "Минимум 60 минут. Доставка с 10:00 до 24:00. При оформлении покажу ближайшее время с учётом графика ресторана.",
                "Кемінде 60 минут. Жеткізу 10:00–24:00. Рәсімдеу кезінде мейрамхананың жұмыс кестесіне сай ең жақын уақытты көрсетемін.",
            )
        )
    if z in (
        "корзина",
        "покажи корзину",
        "что в корзине",
        "покажи мою корзину",
        "что у меня в корзине",
        "моя корзина",
        "себет",
        "себетте не бар",
        "себетти корсет",
        "cart",
    ):
        return basket(s)
    if z in (
        "оператор",
        "позови оператора",
        "соедините с оператором",
        "позовите оператора",
        "нужен оператор",
        "оператормен байланыс",
        "операторды шакыр",
        "оператор керек",
        "связаться с оператором",
        "помощь оператора",
    ) or (z.startswith(("оператор ", "оператору ")) and not restricted(z)):
        return Reply(
            tr(
                "Обращение отправлено оператору. Ответ появится здесь.",
                "Өтініш операторға жіберілді. Жауап осында келеді.",
            ),
            action="help",
            subject=text[:400],
        )
    personal = guest_parts(s, z) if s.waiting not in FLOW else None
    # Only a recognised group preference may bypass the generic exclusion
    # handler. Allergies and any other ingredient restrictions take precedence.
    safety_text = _NO_MEAT.sub(" ", z) if personal else z
    if (
        restricted(safety_text)
        or re.search(
            r"\bбез остр\w* соус\w*|\bкроме\b.*\b(?:молок\w*|орех\w*|яиц|арахис\w*|кунжут\w*|соя|глютен\w*|мяс\w*)\b",
            z,
        )
        or (
            (
                s.choices
                or s.cart
                or s.offer
                or s.last
                or z.startswith(("там ", "онда "))
            )
            and "?" in text
            and re.fullmatch(
                r"(?:(?:а|ал|там|онда|есть|бар) )*(?:орех\w*|молок\w*|сливки|арахис\w*|яйц\w*|жангак\w*|сут|жумыртка\w*|кунжут\w*)",
                z,
            )
        )
    ):
        s.restriction = text[:300]
        s.review = None
        return Reply(
            tr(
                "В меню нет полного состава. Соусы и специи могут быть не указаны. Не могу гарантировать отсутствие аллергена. Передаю вопрос оператору для проверки на кухне. Оформление приостановлено.",
                "Мәзірде толық құрам жоқ. Тұздықтар мен дәмдеуіштер көрсетілмеуі мүмкін. Аллергеннің жоқтығына кепілдік бере алмаймын. Асүйден нақтылау үшін операторға жіберемін. Рәсімдеу тоқтатылды.",
            ),
            events=[("blocked", "diet")],
            action="help",
            subject=s.restriction
            + (
                " · " + ", ".join(s.cart or s.offer or s.choices)
                if (s.cart or s.offer or s.choices)
                else ""
            ),
        )
    if s.restriction:
        return Reply(
            tr(
                "Нужна проверка кухни. Для уточнений напишите «Оператор» и вопрос.",
                "Асүйдің тексеруі керек. «Оператор» деп сұрағыңызды жазыңыз.",
            )
        )
    if z in (
        "сколько стоит доставка по городу",
        "какая цена доставки",
        "цена доставки",
        "стоимость доставки",
        "доставка сколько стоит",
        "сколько стоит доставка",
        "какая стоимость доставки",
        "условия доставки",
        "сколько доставка",
        "жеткизу шарттары",
        "жеткизу канша турады",
        "жеткизу багасы",
        "жеткизу куны канша",
    ):
        return Reply(
            tr(
                "Доставка с 10:00 до 24:00, минимум 60 минут. По городу бесплатно от 7 000 ₸, в пригород от 15 000 ₸. Иначе от 600 ₸, тариф согласуем отдельно.",
                "Жеткізу 10:00–24:00, кемінде 60 минут. Қалада 7 000 ₸, қала сыртында 15 000 ₸ бастап тегін. Басқа жағдайда 600 ₸ бастап, құнын бөлек келісеміз.",
            )
        )
    if info_answer := order_questions(s, z, now):
        return info_answer
    if s.waiting not in FLOW and (details := previous_details(s, z)):
        return details
    if fav := favorite_action(s, z, now):
        return fav
    if s.hot and (
        z in ("меню", "покажи меню", "мазир", "барин корсет")
        or (
            not re.search(r"\b(?:остр\w+|а[щш]ы)\b", z)
            and query_of(text)
            in (
                "вода",
                "чай",
                "кофе",
                "кола",
                "айран",
                "сок",
                "напиток",
                "компот",
                "лимонад",
                "десерт",
            )
        )
    ):
        s.hot = False
    title = requested_title(text)
    if title and z != title and s.waiting not in FLOW:
        # Preserve "два сыра" and other numerals that belong to a dish.
        s.query = query_of(title)
        s.choice_qty = 1
        s.skipped = []
        s.requested = []
        s.past_sets = []
        s.low_first = False
        s.waiting = ""
        return recommend(s, s.query, now)
    if (
        not title
        and (
            re.search(r"(?<!\w)[-−]\s*\d+|\d+[.,]\d+", text)
            and not re.search(r"\b(?:адрес|мекенжай)\b", z)
        )
        and (
            s.waiting not in {"address", "comment", "time"}
            and not re.search(r"\b\d{1,2}\.\d{2}\b", text)
            or re.search(r"\b(?:добав\w*|закаж\w*|убер\w*|кос|set|add|измени)\b", z)
        )
    ):
        return Reply(
            tr(
                "Укажите целое положительное количество и сумму. Корзина не изменилась.",
                "Саны мен сомасын бүтін оң санмен жазыңыз. Себет өзгерген жоқ.",
            )
        )
    if (
        not title
        and s.waiting not in ("comment", "address")
        and (edited := edit_cart(s, z, now))
    ):
        return edited
    categories = [
        ("Горячие блюда", "Ыстық тағамдар", ""),
        ("Супы", "Сорпалар", "суп"),
        ("Салаты", "Салаттар", "салат"),
        ("Пицца", "Пицца", "пицца"),
        ("Напитки", "Сусындар", "напиток"),
        ("Десерты", "Десерттер", "десерт"),
    ]
    if s.waiting == "category":
        s.waiting = ""
        if z in ("1", "2", "3", "4", "5", "6"):
            s.query = categories[int(z) - 1][2]
            s.choice_qty = 1
            return recommend(s, s.query, now)
    if s.waiting not in FLOW and z in (
        "меню",
        "покажи меню",
        "покажите меню",
        "меню ресторанов",
        "мазирди корсет",
        "мазир корсет",
        "барин корсет",
        "мазир",
        "что есть",
        "что есть в меню",
        "не бар",
        "кандай тагамдар бар",
        "какие есть блюда",
    ):
        s.waiting = "category"
        s.query = s.extra = ""
        s.offer = {}
        s.choices = []
        s.skipped = []
        s.requested = []
        labels = [tr(ru, kk) for ru, kk, _ in categories]
        return Reply(
            tr("Что показать? Выберите номер.", "Нені көрсетейін? Нөмірін таңдаңыз.")
            + "\n"
            + "\n".join(f"{i}. {label}" for i, label in enumerate(labels, 1)),
            buttons=[[label, str(i)] for i, label in enumerate(labels, 1)],
        )
    if s.cart and not s.choices and not s.offer and s.waiting not in FLOW:
        quote_qty = re.fullmatch(
            r"(?:(?:а |ал )?(?:можно |сколько за |сколько будет за |маган ))(\d+)(?: дана| порц\w*| бола ма)?",
            numbered(z),
        )
        if quote_qty and not re.search(r"\bторт\b", text.lower()):
            n = int(quote_qty[1])
            if len(s.cart) != 1 or not 1 <= n <= 100:
                return Reply(
                    tr(
                        "Уточните блюдо и количество от 1 до 100.",
                        "Тағамды және санын нақтылаңыз (1–100).",
                    )
                )
            k = next(iter(s.cart))
            d = MENU[k]
            line = rows_text([d.card(n)], lang=s.lang)
            return Reply(
                line
                + "\n"
                + tr(
                    f"Без доставки. Корзина не изменилась. Чтобы изменить количество, напишите «Сделай {n}».",
                    f"Жеткізу ақысы есепке алынбады. Себет өзгерген жоқ. Санды өзгерту үшін «Саны {k} {n}» деп жазыңыз.",
                )
            )
    if s.choices and s.waiting not in FLOW and s.query and not s.guests:
        revised = re.fullmatch(
            r"(?:а |ал |нет |жок )?(?:можно |давай |мне |хочу |тогда |лучше |сделай |болсын |маган )(\d+)(?: шт\w*| порц\w*| дана| керек| болсын)?",
            numbered(z),
        )
        if revised and not re.search(r"\bторт\b", text.lower()):
            if not 1 <= int(revised[1]) <= 100:
                return Reply(tr("Количество от 1 до 100.", "Саны 1–100."))
            s.choice_qty = int(revised[1])
            return recommend(s, s.query, now)
    if s.choices and s.waiting not in FLOW:
        howmany = re.fullmatch(
            r"(?:(?:а |ал )?(?:сколько (?:будет |стоит |стоят )?(?:за )?|цена за |почем |по ))(\d+)(?: порц\w*| штук\w*)?|(?:ал )?(\d+)(?: дана| порция)? канша(?: турады)?",
            numbered(z),
        )
        if howmany:
            n = int(howmany[1] or howmany[2])
            if not 1 <= n <= 100:
                return Reply(tr("Количество от 1 до 100.", "Саны 1–100."))
            cards = [MENU[k].card(n) for k in s.choices]
            return Reply(
                tr(
                    "Цена за выбранное количество, без доставки. Номер варианта по-прежнему добавит ",
                    "Жеткізусіз бағасы. Нұсқаның нөмірін жазсаңыз, себетке қосылатын саны ",
                )
                + str(s.choice_qty)
                + "."
                + "\n"
                + rows_text(cards, numbered=True, lang=s.lang)
            )
    cheap = bool(
        re.fullmatch(
            r"(?:(?:а|что|есть|можно|тогда|давай|енди|тагы|еще|хочу) )*(?:подешевле|дешевле|самое дешевое|дешевый вариант|что нибудь дешевле|арзанырак|арзандау|арзаны|ен арзан)(?: есть| бар ма| барма| вариант| пожалуйста)?",
            z,
        )
    )
    more = z in (
        "еще",
        "еще варианты",
        "покажи еще",
        "покажи еще варианты",
        "а есть еще",
        "а что еще",
        "есть еще",
        "еще есть",
        "тагы корсет",
        "баскасы бар ма",
        "другие варианты",
        "что еще",
        "а еще",
        "другой вариант",
        "тагы",
        "тагы бар ма",
        "баска",
        "баска нуска",
        "баска нускалар",
        "more",
    )
    if s.waiting == "protein" and (cheap or more):
        return Reply(
            tr("Сначала уточните, какое мясо хотите.", "Алдымен ет түрін таңдаңыз.")
        )
    if (
        (cheap or more)
        and s.waiting not in FLOW
        and (s.query or s.choices or s.offer or s.requested)
    ):
        if s.requested:
            if more:
                trial = s.model_copy(deep=True)
                if s.offer:
                    trial.past_sets.append(sorted(s.offer))
                if (
                    not s.offer
                    or len(trial.past_sets) > 40
                    or not list_reply(trial, now).cards
                ):
                    return Reply(
                        tr(
                            "Другого набора в этих условиях нет. Сохранил предыдущий вариант.",
                            "Бұл шарттармен басқа жинақ жоқ. Алдыңғы нұсқа сақталды.",
                        )
                    )
                s.past_sets = trial.past_sets
            else:
                s.past_sets = []
            return list_reply(s, now)
        group = bool(s.offer or (s.guests and s.guests > 1))
        if cheap:
            s.low_first = True
        else:
            newskip = list(dict.fromkeys(s.skipped + list(s.offer or s.choices)))[:800]
            if not candidates(s.model_copy(update={"skipped": newskip}), now, s.query):
                return Reply(
                    tr(
                        "Других подходящих вариантов нет. Измените запрос.",
                        "Басқа нұсқа жоқ. Сұранысты өзгертіңіз.",
                    )
                )
            s.skipped = newskip
        out = recommend(s, s.query, now, group)
        if cheap and out.cards:
            out.text = (
                tr("Сначала самые доступные.\n", "Алдымен ең арзаны.\n") + out.text
            )
        return out
    mild_request = _MILD.search(z)
    hot_request = (
        not personal
        and not mild_request
        and re.search(r"\b(остр(?:ое|ого|ая|ый|ые|ую|ых|ой)|поострее|а[щш]ы)\b", z)
        and not re.search(r"состав|насколько|\b(?:или|ли)\b|а[щш]ы ма\b", z)
    )
    if personal:
        s.hot = s.mild = False
        s.review = None
    elif mild_request:
        s.mild = True
        s.hot = False
        s.review = None
        if any(not mild_ok(MENU[i], s) for i in s.cart):
            return Reply(
                tr(
                    "В корзине есть позиция с признаком остроты. Удалите её или обратитесь к оператору.",
                    "Себетте ащы тағам бар. Оны өшіріңіз немесе операторға жазыңыз.",
                )
            )
    elif hot_request:
        s.hot = True
        s.mild = False
        s.review = None
    if (
        s.mild
        and any(not mild_ok(MENU[i], s) for i in s.cart)
        and not re.search("убер|удал|remove|алып таста", z)
    ):
        return Reply(
            tr("Сначала удалите острое блюдо.", "Алдымен ащы тағамды өшіріңіз.")
        )
    # Повторяем подбор по прошлому запросу, сохраняя гостей и лимит.
    if (
        s.mild
        and re.fullmatch(
            r"(?:а |можно |то же но )?(?:без остр\w*|не ?остр\w*|ащы емес|ащысыз)(?: пж)?",
            z,
        )
        and (s.choices or s.offer or s.cart)
    ):
        if s.cart:
            return Reply(
                tr(
                    "В корзине нет блюд с отметкой «острое».",
                    "Себетте ащы деп белгіленген тағам жоқ.",
                )
                + food_note(s)
            )
        if s.requested:
            s.past_sets = []
            return list_reply(s, now)
        return recommend(s, s.query, now, bool(s.offer))
    if z in (
        "нет",
        "жок",
        "no",
        "не надо",
        "не нужно",
        "нет спасибо",
        "без добавок",
        "больше ничего",
    ) or re.match("нет (?:больше|ничего)|больше ничего|баска ештене", z):
        s.declined = True
        s.extra = ""
        if s.offer:
            s.offer = {}
            return Reply(
                tr(
                    "Набор не добавил. Что поменять?",
                    "Жинақты қоспадым. Нені өзгертейік?",
                )
            )
        if s.waiting == "comment":
            s.comment = "—"
            return checkout(s, now)
        return Reply(
            tr("Хорошо, без дополнений.", "Жақсы, қоспаймыз."),
            buttons=[[tr("Оформить", "Рәсімдеу"), "/checkout"]] if s.cart else [],
        )
    if (
        z in ("да", "да добавь", "ия", "иа", "кос", "yes", "добавь")
        and s.extra
        and s.cart
    ):
        return add(s, {s.extra: 1})
    if (
        z
        in (
            "добавь набор",
            "добавить набор",
            "жинакты кос",
            "весь набор",
            "беру набор",
            "bundle",
            "беру все",
            "да",
            "ия",
        )
        and s.offer
    ):
        return add(s, s.offer)
    if (
        z in ("добавь набор", "добавить набор", "жинакты кос", "bundle", "беру набор")
        and not s.offer
    ):
        return Reply(
            tr(
                "Сначала подберём набор. На сколько человек?",
                "Алдымен жинақ таңдайық. Неше адамға?",
            )
        )
    if z in (
        "оформить",
        "оформить заказ",
        "оформи заказ",
        "оформи",
        "перейти к оформлению",
        "тапсырысты расимдеу",
        "тапсырысты расимде",
        "к оформлению",
        "расимдеу",
        "тапсырыс беру",
        "checkout",
        "готово",
        "дальше",
    ):
        s.extra = ""
        s.waiting = "checkout"
        return checkout(s, now)
    if z in (
        "привет",
        "салем",
        "салеметсиз бе",
        "салеметсиздер ме",
        "саламатсыз ба",
        "саламатсыздар ма",
        "кайырлы кеш",
        "кайырлы тан",
        "доброе утро",
        "здравствуйте",
        "кайырлы кун",
        "добрый день",
        "добрый вечер",
        "помощь",
        "меню",
        "что умеешь",
        "тамактар",
    ):
        return Reply(
            tr(
                "Сәлем! Я помогу выбрать из 8 ресторанов Актобе. Напишите блюдо или бюджет и число гостей. «Корзина», «Оформить», «Статус», «Оператор». Для голоса — «Голос русский», «Голос қазақша» или «Голос авто».",
                "Сәлем! Ақтөбедегі 8 мейрамханадан таңдаймын. Тағамды немесе бюджет пен адам санын жазыңыз. «Себет», «Рәсімдеу», «Оператор». Дауыс үшін «Дауыс қазақша», «Дауыс орысша» немесе «Дауыс авто» деп жазыңыз.",
            )
        )
    if z in ("спасибо", "рахмет", "ракмет"):
        return Reply(tr("Пожалуйста!", "Оқасы жоқ!"))
    if re.search(r"все рестораны|какие рестораны|барлык мейрамхана", z):
        return Reply("\n".join(REST))
    if re.search(r"\b(?:добавь|закажи|измени|убери)\b.*\bmk\d+\b.*\b(?:по|за) \d+", z):
        return Reply(
            tr(
                "Цены фиксированы. Укажите ID и количество без цены.",
                "Баға тұрақты. ID мен санын ғана жазыңыз.",
            )
        )
    if z in (
        "измени время",
        "изменить время",
        "другое время",
        "уакытты озгерт",
        "баска уакыт",
    ):
        s.target = None
        s.review = None
        return checkout(s, now)
    if (
        len(text) > 900
        or any(len(x) > 8 for x in re.findall(r"\d+", text))
        or re.search(
            r"(?:добав\w*|закаж\w*|количество|кос|set|add)\s*[-−]|\b\d+[.,]\d+\s*(?:шт|порц|блюд|тенге)",
            text,
            re.IGNORECASE,
        )
    ):
        return Reply(
            tr(
                "Проверьте ввод. Нужно целое количество от 1 до 100.",
                "Енгізуді тексеріңіз. Бүтін сан 1–100 аралығында.",
            )
        )
    # Адрес и комментарий принимаем прямо в шаге оформления, без отправки в ИИ.
    if s.cart and z in (
        "измени адрес",
        "изменить адрес",
        "другой адрес",
        "поменяй адрес",
        "мекенжайды озгерт",
        "мекенжайды ауыстыр",
        "address",
    ):
        s.address = ""
        s.zone = None
        s.mode = "delivery"
        s.review = None
        return checkout(s, now)
    if s.cart and z in (
        "измени оплату",
        "изменить оплату",
        "другой способ оплаты",
        "поменяй оплату",
        "толемди озгерт",
        "pay",
    ):
        s.review = None
        s.pay = None
        return checkout(s, now)
    if s.waiting == "address" or z.startswith(("адрес ", "мекенжай ")):
        if z not in (
            "самовывоз",
            "pickup",
            "озим алып кетемин",
            "город",
            "пригород",
            "city",
            "suburb",
        ):
            address = re.sub(
                r"^(адрес|мекенжай)[: ]*", "", text, flags=re.IGNORECASE
            ).strip()
            if not (
                4 <= len(address) <= 180
                and re.search(r"[а-яәіңғүұқөһa-z]", address, re.IGNORECASE)
                and re.search(r"\d", address)
            ):
                return Reply(
                    tr(
                        "Нужны улица и номер дома.",
                        "Сынақ үшін ойдан шығарылған көше мен үйді жазыңыз.",
                    )
                )
            s.address = address
            s.mode = "delivery"
            s.zone = zone_of(text) or s.zone
            s.review = None
            return checkout(s, now)
    if s.waiting == "comment" or z.startswith(("комментарий ", "пикир ")):
        if len(text) > 250:
            return Reply(tr("До 250 символов.", "250 таңбаға дейін."))
        s.comment = (
            "—"
            if z
            in (
                "skip",
                "без комментария",
                "без комментариев",
                "пропустить",
                "пикир жок",
                "без пожеланий",
                "жок",
            )
            else text
        )
        return checkout(s, now)
    if s.waiting == "branch" and z in ("1", "2", "67", "52а", "52"):
        s.branch = 0 if z in ("1", "67") else 1
        return checkout(s, now)
    if (
        re.search(
            r"график|часы|до скольки|когда открыт|режим работ|когда закр|филиал|кайда|нешеге дейин|адрес$|где наход",
            z,
        )
        and "достав" not in z
    ):
        r = parameters(text, s, now)["rest"] or s.restaurant
        if not r:
            return Reply(
                tr(
                    "Для какого ресторана показать график?",
                    "Қай мейрамхананың кестесін көрсетейін?",
                )
            )
        return Reply(
            r
            + "\n"
            + "\n".join(
                f"{b['address']} · {b['opens']}–{b['closes']} · "
                + (tr("открыто", "ашық") if opened(b, now) else tr("закрыто", "жабық"))
                for b in REST[r]["branches"]
            )
        )
    if re.search(r"закрыт\w* ресторан|жабык мейрамхана", z):
        return Reply(
            tr(
                "Для закрытого ресторана доступен только предзаказ. Укажите название и желаемое время.",
                "Жабық мейрамханаға тек алдын ала тапсырыс беріледі. Атауы мен уақытын жазыңыз.",
            )
        )
    if re.search(r"^(/?set|/?add|добавь|измени) .*[-−]\d", text, re.IGNORECASE):
        return Reply(tr("Количество от 1 до 100.", "Саны 1–100."))
    if (
        z.startswith("set ")
        or re.search(r"количество|измени|сделай|озгерт|^саны ", z)
        and re.search("mk[0-9]", z)
    ):
        m = re.search(r"(mk\d+) (?:на |до )?(\d+)$", z)
        if not m or m[1].upper() not in s.cart:
            return Reply(
                tr(
                    "Укажите ID в корзине и количество.",
                    "Себеттегі ID мен санын жазыңыз.",
                )
            )
        return change(s, {**s.cart, m[1].upper(): int(m[2])})
    if re.search(r"\b(убер\w*|удал\w*|алып таста|remove|ошир\w*)\b", z):
        cart = s.cart.copy()
        if not cart:
            return basket(s)
        if "напит" in z or "сусын" in z:
            cart = {k: v for k, v in cart.items() if MENU[k].kind != "drink"}
        else:
            ids = [d.id for d in search(query_of(text)) if d.id in cart]
            if len(ids) != 1:
                return Reply(
                    tr("Уточните ID позиции для удаления.", "Өшіру үшін ID жазыңыз.")
                )
            n = quantity(z) or cart[ids[0]]
            if n >= cart[ids[0]]:
                del cart[ids[0]]
            else:
                cart[ids[0]] -= n
        if re.search("основн|негизги", z) and re.search("добав|кос", z):
            mains = [k for k in cart if MENU[k].kind == "main"]
            if len(mains) != 1:
                return Reply(
                    tr(
                        "Какое основное блюдо повторить? Уточните ID. Корзину пока не менял.",
                        "Қай тағамды қайталаймыз? ID жазыңыз. Себет өзгерген жоқ.",
                    )
                )
            cart[mains[0]] += quantity(z) or 1
        if cart == s.cart:
            return Reply(
                tr(
                    "Отдельного напитка нет. Состав комбо меняет только кухня.",
                    "Бөлек сусын жоқ. Жинақты тек асүй өзгерте алады.",
                )
            )
        s.declined = True
        s.extra = ""
        return change(s, cart)
    if (
        re.fullmatch(
            r"(?:измени|сделай|поменяй) (?:количество )?(?:на )?\d+\s*(?:штук|шт|порции|порций)?",
            numbered(z),
        )
        and len(s.cart) == 1
    ):
        return change(s, {next(iter(s.cart)): int(re.search(r"\d+", numbered(z))[0])})
    if s.waiting not in FLOW:
        for n, pattern in enumerate(
            (
                r"перв(?:ый|ую)|биринши(?:си|син)?",
                r"втор(?:ой|ую)|екинши(?:си|син)?",
                r"трет(?:ий|ью)|ушинши(?:си|син)?",
            ),
            1,
        ):
            if re.fullmatch(
                r"(?:добавь |беру |возьму |выбираю |давай )?(?:"
                + pattern
                + r")(?: вариант| нуска| кос)?",
                z,
            ):
                if not s.choices:
                    return Reply(
                        tr(
                            "Нет активного списка. Уточните блюдо или измените бюджет.",
                            "Белсенді тізім жоқ. Тағамды нақтылаңыз немесе бюджетті өзгертіңіз.",
                        )
                    )
                if n > len(s.choices):
                    return Reply(
                        tr("Выберите номер из списка.", "Тізімнен нөмірді таңдаңыз.")
                    )
                z = str(n)
                break
    if z.startswith("pick "):
        code = z[5:].upper()
        if s.waiting in FLOW or code not in s.choices or s.choice_qty != 1:
            return Reply(
                tr(
                    "Этот вариант уже неактуален. Повторите поиск.",
                    "Бұл нұсқа ескірді. Қайта іздеңіз.",
                )
            )
        return add(s, {code: 1})
    if (
        s.choices
        and re.fullmatch(r"(?:добавь |беру |вариант )?[1-3]", z)
        and s.waiting not in FLOW
    ):
        idx = int(z[-1]) - 1
        if idx < len(s.choices):
            return add(s, {s.choices[idx]: s.choice_qty})
    explicit = re.fullmatch(
        r"(?:add |добавь |добавить |кос |закажи )?(mk\d{3,6})(?: (\d+))?", z
    )
    if explicit:
        code = explicit[1].upper()
        if code not in MENU:
            return Reply(
                tr("Такой позиции нет в доступном меню.", "Мәзірде мұндай тағам жоқ.")
            )
        if z.startswith("mk") and not explicit[2]:
            s.query = code
            s.choice_qty = 1
            s.skipped = []
            s.requested = []
            return recommend(s, code, now, info=True)
        return add(s, {code: int(explicit[2] or 1)})
    if s.waiting not in {"comment", "address"} and z not in TITLES:
        text = spoken_terms(text)
        corrected = re.split(r"\b(?:хотя нет|вернее|точнее|жок дурысы)\b", norm(text))
        if (
            len(corrected) == 2
            and not s.cart
            and not restricted(z)
            and re.search(r"\b(?:и|жане|мен)\b", corrected[1])
            and not re.search(
                r"достав|тенге|бюджет|до \d|без |емес|остр|тыс|кроме|аллер|ерте|завтра",
                corrected[0],
            )
        ):
            if parse_list(corrected[1]):
                text = corrected[1]
    p = parameters(text, s, now)
    commands = {
        "pickup": ("mode", "pickup"),
        "delivery": ("mode", "delivery"),
        "cash": ("pay", "cash"),
        "card": ("pay", "card"),
        "kaspi": ("pay", "kaspi"),
        "city": ("zone", "city"),
        "suburb": ("zone", "suburb"),
        "карта": ("pay", "card"),
    }
    if z in commands:
        key, v = commands[z]
        p[key] = v
    if re.search("ближайш|ен жакын|как можно скор|казир|^soon$|сейчас", z) and s.cart:
        p["target"] = choose(
            s.restaurant,
            now + timedelta(minutes=5),
            p["mode"] or s.mode,
            branch=s.branch,
        )[0]
    if s.waiting == "time" and re.fullmatch(r"\d{1,2}", z) and int(z) < 24:
        p["target"] = now.replace(hour=int(z), minute=0, second=0, microsecond=0)
    if re.search(r"\b\d{1,2}:\d{2}", text) and not p["target"]:
        return Reply(
            tr("Проверьте время, например 19:30.", "Уақытты тексеріңіз, мысалы 19:30.")
        )
    if z in (
        "без лимита",
        "без бюджета",
        "убрать лимит",
        "шекти алып таста",
        "шектеусиз",
    ):
        s.budget = None
        s.review = None
        if s.requested:
            return list_reply(s, now)
        if s.query and not s.cart:
            return recommend(s, s.query, now, bool(s.guests and s.guests > 1))
        return basket(s)
    q = query_of(text)
    if mild_request and not personal:
        q = query_of(_MILD.sub(" ", price_text(text)))
    meal_request = bool(
        re.search(r"\b(?:тамак\w*|тагам\w*|ас|ед[ауые]|блюд\w*|поесть|покушать)\b", z)
    )
    # Budget and heat are constraints, not a dish name for the intent model.
    parts = (
        parse_list(text)
        if s.waiting not in FLOW
        and not re.search(r"убер|удал|состав|описани|курам|аластат", z)
        else []
    )
    words = menu_words(text)
    refinement = False
    if (
        not personal
        and s.waiting not in FLOW
        and not requested_title(text)
        and not re.search(r"\bmk\d+\b", z)
        and (protein_terms(q) or q in DETAILS)
    ):
        q, refinement = _refine_food(s, q, words)
        if refinement:
            parts = []
            if not q:
                s.choices = []
                s.offer = {}
                s.requested = []
                heads = _dish_heads(query_of(text)) or _dish_heads(s.query)
                s.query = heads[0] if len(heads) == 1 else ""
                s.waiting = "protein"
                return Reply(
                    tr(
                        "Какое мясо выбрать? Напишите, из чего приготовить блюдо.",
                        "Қандай ет керек? Қай еттен дайындағанын қалайсыз?",
                    )
                )
        else:
            parts = _food_parts(parts, q)
            if (
                len(_dish_heads(q)) == 1
                and len(set(protein_terms(q))) == 2
                and re.search(r"\b(?:или|либо|немесе)\b", words)
            ):
                kind = _dish_heads(q)[0]
                s.choices, s.requested, s.offer, s.query = [], [], {}, kind
                s.waiting = "protein"
                s.choice_qty = 1
                if p["budget"] is not None and 1 <= p["budget"] <= 10000000:
                    s.budget = p["budget"]
                buttons = [
                    [
                        _food_label(item, s.lang),
                        _food_label(kind, s.lang) + " " + _food_label(item, s.lang),
                    ]
                    for item in dict.fromkeys(protein_terms(q))
                ]
                a, b = (btn[0] for btn in buttons)
                return Reply(
                    tr(
                        f"Какой вариант показать первым — {a} или {b}?",
                        f"Алдымен қайсысын көрсетейін — {a} әлде {b}?",
                    ),
                    buttons=buttons,
                )
    basket_request = None
    if s.waiting not in FLOW and z not in TITLES:
        if re.search(
            r"\b(?:ыстык (?:шай|шайы)|горяч\w+ ча\w+|табак |холодн\w+ напит|салкын сусын)",
            z,
        ):
            cleaned = re.sub(
                r"\b(?:ыстық|горяч\w*|холодн\w*|салқын)\s+(?=шай|ча[яй]|напит|сусын)",
                "",
                text,
                flags=re.I,
            )
            cleaned = re.sub(r"\bтабақ\b", "порция", cleaned, flags=re.I)
            parts = parse_list(cleaned)
            if not parts:
                q = query_of(cleaned)
        if p["budget"] and q.endswith(" но"):
            q = q[:-3]
        if q.endswith(" бирак") and mild_request:
            q = q.removesuffix(" бирак")
        fillers = {
            "биз",
            "ертен",
            "сагат",
            "тамакка",
            "бергим",
            "тойып",
            "баримиз",
            "тамактана",
            "аламыз",
            "ба",
            "бизге",
            "ертенги",
            "уйге",
            "кушать",
        }
        if p["guests"] and meal_request and set(q.split()) <= fillers:
            q = ""
        if (
            p["target"]
            and not s.cart
            and not parts
            and not search(q)
            and set(q.split())
            <= fillers | {"дня", "на", "в", "завтра", "хочу", "заказать"}
        ):
            q = ""
        basket_request = re.fullmatch(
            r"(?:маган |мне )?(\d+) ([а-я ]+?) (?:добавь в корзину|себетке кос)(?: потом покажи (?:общую |итоговую )?сумму)?",
            words,
        )
        if basket_request and not parts and search(basket_request[2]):
            p["guests"] = None
            q = basket_request[2]
        else:
            basket_request = None
        if (
            (
                p["budget"]
                and re.search(r"карным|калтамда|у меня всего|всего \d+ тенге", z)
            )
            and not search(q)
            and not keep_ingredients(q)
            and not parts
        ):
            q = ""
            p["guests"] = p["guests"] or 1
        if (
            p["mode"] == "delivery"
            and p["budget"]
            and not p["guests"]
            and not s.cart
            and not parts
            and not search(q)
            and not keep_ingredients(q)
            and re.search("жеткизу акысын|с учетом доставки", z)
        ):
            q = ""
    special = personal or (
        meal_parts(s, words, p["guests"] or s.guests)
        if s.waiting not in FLOW
        and not refinement
        and not (parts and _dish_heads(q) and len(protein_terms(q)) >= 2)
        else None
    )
    if isinstance(personal, list):
        count = guest_count(personal)
        if p["guests"] is not None and p["guests"] != count:
            special = tr(
                f"Гостей {p['guests']}, а пожеланий на {count}. Уточните пожелания для каждого гостя.",
                f"{p['guests']} адамға сұрадыңыз, бірақ {count} адамның қалауын түсіндім. Әрқайсысына не таңдаймыз?",
            )
        else:
            p["guests"] = count
    if isinstance(special, str):
        s.choices = []
        s.offer = {}
        s.requested = []
        s.extra = ""
        return Reply(special)
    if special:
        parts = special
        if all(term in _PROTEINS for term, n in parts):
            p["guests"] = sum(n for term, n in parts)
    if s.waiting not in FLOW and (
        "кроме" in words.split() or "за исключением" in words
    ):
        applied = exclude_dishes(s, words)
        s.offer = {}
        s.choices = []
        s.requested = []
        s.extra = ""
        if not applied:
            return Reply(
                tr(
                    "Какие блюда нужно исключить? Для проверки ингредиентов напишите «Оператор».",
                    "Қай тағамды алып тастау керек? Құрамды тексеру үшін «Оператор» деп жазыңыз.",
                )
            )
        parts = []
        q = ""
    else:
        applied = None
    model = None
    if (
        q
        and not parts
        and not keep_ingredients(q)
        and not (meal_request and (hot_request or mild_request))
        and not text.startswith("/")
        and s.waiting not in FLOW
        and not p["pay"]
        and not re.search(r"адрес|улица|мекенжай|квартира|\d{7}", z)
    ):
        model = ai.analyze(text, s)
    if model:
        s.lang = model.language
        if model.restricted:
            s.restriction = text[:300]
            s.review = None
            return Reply(
                tr(
                    "Нужна проверка состава на кухне. Безопасность не гарантирована. Запрос передан оператору.",
                    "Құрамын асүйден нақтылау керек. Қауіпсіздікке кепілдік жоқ. Операторға жібердім.",
                ),
                action="help",
                subject=s.restriction,
                ai_used=True,
            )
        if model.mild:
            s.mild = True
            s.hot = False
            s.review = None
        for k, a in [("rest", "restaurant"), ("mood", "mood"), ("cuisine", "cuisine")]:
            if p[k] is None:
                p[k] = getattr(model, a)
    if (p["guests"] is not None and not 1 <= p["guests"] <= 100) or (
        p["budget"] is not None and not 1 <= p["budget"] <= 10000000
    ):
        return Reply(
            tr(
                "Укажите 1–100 гостей и положительный бюджет до 10 млн ₸.",
                "1–100 адам және 10 млн ₸ дейінгі оң бюджет көрсетіңіз.",
            )
        )
    if p["rest"] and s.cart and p["rest"] != s.restaurant:
        return Reply(
            tr(
                "Сначала завершите заказ или начните новый для смены ресторана.",
                "Мейрамхананы ауыстыру үшін жаңа тапсырыс бастаңыз.",
            )
        )
    if p["rest"] and p["rest"] != s.rest:
        s.branch = None
    if p["zone"] and s.zone != p["zone"]:
        s.address = ""
    for k, v in p.items():
        if v is not None:
            setattr(s, k, v)
            s.review = None
    if p["zone"] and not p["mode"]:
        s.mode = "delivery"
    if (
        not s.cart
        and s.zone
        and p["zone"]
        and not p["mode"]
        and not any(p[k] for k in ("guests", "budget"))
    ):
        return Reply(
            tr(
                "Зона — город. Бесплатно от 7 000 ₸."
                if s.zone == "city"
                else "Зона — пригород. Бесплатно от 15 000 ₸.",
                "Қала. 7 000 ₸ бастап тегін."
                if s.zone == "city"
                else "Қала сырты. 15 000 ₸ бастап тегін.",
            )
            + tr(
                " Ниже порога доставка от 600 ₸, тариф уточнит оператор.",
                " Одан төмен болса 600 ₸ бастап, оператор нақтылайды.",
            )
        )
    if (
        s.cart
        and not parts
        and (
            any(p[k] for k in ("pay", "mode", "target", "zone"))
            or s.waiting in FLOW
            and not re.search("добав|закаж|кос", z)
        )
    ):
        return checkout(s, now)
    if (
        not s.cart
        and (
            p["mode"]
            or p["zone"]
            or p["target"]
            or re.search("стоимость доставки|доставк|жеткиз", z)
        )
        and not p["guests"]
        and not p["budget"]
        and not search(q)
        and not parts
    ):
        r = s.rest
        t = (
            choose(r, now, s.mode, s.target)[0]
            if r
            else min(choose(rr, now, s.mode, s.target)[0] for rr in REST)
        )
        if s.target and s.target < t and s.target != now:
            return Reply(
                tr(
                    "К этому времени не успеем. Нужно минимум 60 минут. Ближайший вариант — ",
                    "Үлгермейміз. Кемінде 60 минут қажет. Ең ерте уақыт ",
                )
                + at(t)
                + tr(
                    ", зависит от ресторана. Что приготовить?",
                    ", мейрамханаға байланысты. Не дайындаймыз?",
                ),
                events=[("blocked", "time")],
            )
        rule = (
            tr(
                "Доставка 10:00–24:00. Минимум 60 минут. ",
                "Жеткізу 10:00–24:00. Кемінде 60 минут. ",
            )
            if s.mode != "pickup"
            else tr(
                "Самовывоз минимум через 60 минут. ",
                "Өзіңіз алып кету кемінде 60 минуттан кейін. ",
            )
        )
        if s.mode != "pickup":
            rule += tr(
                "Город от 7 000 ₸, пригород от 15 000 ₸ бесплатно. Ниже порога от 600 ₸, тариф уточнит оператор. ",
                "Қалада 7 000 ₸, қала сыртында 15 000 ₸ бастап тегін. Одан төмен болса 600 ₸ бастап, оператор нақтылайды. ",
            )
            rule += {
                "city": tr("Зона — город. ", "Аймақ — қала. "),
                "suburb": tr("Зона — пригород. ", "Аймақ — қала сырты. "),
            }.get(s.zone, tr("Уточните зону. ", "Аймақты нақтылаңыз. "))
        return Reply(
            rule
            + tr("Не раньше ", "Ең ерте ")
            + at(t)
            + tr(
                ", зависит от ресторана. Что приготовить?",
                ", мейрамханаға байланысты. Не дайындаймыз?",
            ),
            events=[("blocked", "time")] if s.target and s.target < t else [],
        )
    if (
        s.waiting not in FLOW
        and not applied
        and (comparison := compare_options(s, words, now))
    ):
        return comparison
    if (
        p["mode"] == "delivery"
        and p["budget"]
        and not s.guests
        and not s.cart
        and not parts
        and not q
    ):
        return ask(
            s,
            "guests",
            f"Учитываю доставку в лимите {money(s.budget)}. На сколько человек? Затем уточню зону и тариф.",
            f"Жеткізуді {money(s.budget)} шегінде есептеймін. Неше адамға? Содан кейін аймақ пен тарифті нақтылаймын.",
        )
    if applied:
        if (
            not s.cart
            and p["budget"]
            and not p["guests"]
            and re.match(r"^(?:я )?(?:хочу|мне|маган) ", z)
        ):
            s.guests = None
        s.query = ""
        s.choice_qty = 1
        s.waiting = ""
        s.low_first = bool(re.search("дешев|арзан", z))
        if not candidates(s, now, ""):
            return Reply(
                tr(
                    "Подходящих блюд с этими исключениями нет.",
                    "Осы шарттарға сай тағам жоқ.",
                )
            )
        return recommend(s, "", now, bool(s.guests and s.guests > 1))
    if parts:
        s.past_sets = []
        s.requested = parts
        s.skipped = []
        s.low_first = False
        result = list_reply(s, now)
        if re.search("холодн|салкын|ыстык шай|горяч\\w+ ча", z):
            result.text += tr(
                "\nТемпературу напитка уточните у оператора.",
                "\nСусынның температурасын оператордан нақтылаңыз.",
            )
        return result
    if s.waiting == "protein" and not q and (p["budget"] or p["guests"]):
        return Reply(tr("Учту. Какое мясо выбрать?", "Ескеремін. Қай етті таңдайсыз?"))
    if s.requested and not q and (p["budget"] or p["guests"]):
        if p["guests"]:
            if (
                all(term in _PROTEINS for term, n in s.requested)
                and sum(n for _, n in s.requested) != s.guests
            ) or (guest_count(s.requested) and guest_count(s.requested) != s.guests):
                s.offer = {}
                s.requested = []
                s.extra = ""
                return Reply(
                    tr(
                        "Изменилось число гостей. Уточните, сколько порций каждого вида нужно.",
                        "Адам саны өзгерді. Әр тағамнан қанша порция керек?",
                    )
                )
            if (
                any(term == "второе" for term, n in s.requested)
                and len({n for _, n in s.requested}) == 1
            ):
                s.requested = [(term, s.guests) for term, n in s.requested]
            s.past_sets = []
        return list_reply(s, now)
    if q or meal_request:
        s.skipped = []
        s.low_first = bool(
            re.search(
                r"\b(подешевле|дешевле|дешев\w*|ен арзан|арзанырак|арзандау)\b", z
            )
        )
        s.requested = []
    suggested = False
    if model and model.dish and not search(q) and search(model.dish):
        q = model.dish
        suggested = True
    followup = False
    if (
        (p["guests"] or p["budget"])
        and not q
        and not (meal_request or hot_request)
        and s.query
        and (
            s.waiting == "guests"
            or s.choices
            or s.offer
            or (not s.cart and search(s.query))
        )
    ):
        q = s.query
        followup = True
    if s.waiting == "guests" and not p["guests"] and numbered(z).isdigit():
        return Reply(tr("Укажите от 1 до 100 гостей.", "1–100 адамды көрсетіңіз."))
    if model and model.intent == "hours" and s.restaurant:
        return Reply(
            s.restaurant
            + "\n"
            + "\n".join(
                f"{b['address']} · {b['opens']}–{b['closes']}"
                for b in REST[s.restaurant]["branches"]
            ),
            ai_used=True,
        )
    if model and model.intent == "recommend" and not model.dish and not search(q):
        q = ""
    if p["rest"] and not q and not p["guests"] and not p["budget"]:
        return recommend(s, "", now, ai_ok=bool(model))
    # «Қосылған» means “with” in a dish name, not a request to add it.
    is_add = (
        not refinement
        and z not in TITLES
        and bool(
            re.search(
                r"\b(добав\w*|закаж\w*|беру|полож\w*|кос|косшы|косыныз(?:шы)?|аламын|хочу заказать)\b",
                z,
            )
        )
    )
    count = quantity(text)
    if is_add and count is not None and not 1 <= count <= 100:
        return Reply(
            tr("Допустимое количество от 1 до 100.", "1–100 данаға дейін."),
            events=[("blocked", "quantity")],
        )
    if basket_request:
        count = int(basket_request[1])
    elif followup:
        count = s.choice_qty
    elif not s.guests and q and z not in TITLES:
        # Remove monetary expressions before looking for "хочу 2 донера до 5000".
        amounts = price_text(text)
        if "төрт" not in text.lower():
            amounts = re.sub(r"\bторт\b", "тортик", amounts)
        amounts = numbered(amounts)
        amounts = re.sub(
            r"\b(?:до|лимит|за|бюджет|на|для|нас|к) \d+\b|\b\d+ (?:тг|тенге\w*|чел\w*|адам\w*|киси\w*|гост\w*|минут\w*|час\w*|сагат\w*|мл|гр|г|л|кг)\b",
            " ",
            amounts,
        )
        m = re.search(r"\b(\d{1,3}) (?=[а-я])", amounts)
        if m and not re.search(r"\d+[.,]\d+|[-−]\d", text):
            count = int(m[1])
        elif p["budget"] and count == p["budget"]:
            count = None
    if refinement and count is None and not s.guests:
        count = s.choice_qty
    if count is not None and not 1 <= count <= 100:
        return Reply(
            tr("Допустимое количество от 1 до 100.", "1–100 данаға дейін."),
            events=[("blocked", "quantity")],
        )
    s.choice_qty = count or 1
    if (
        p["budget"]
        and re.search(r"\bпо \d{3,}\b", price_text(text))
        and q
        and s.choice_qty > 1
    ):
        if p["budget"] * s.choice_qty > 10000000:
            return Reply(tr("Проверьте сумму.", "Соманы тексеріңіз."))
        s.budget = p["budget"] * s.choice_qty
    if is_add and q and not suggested and not basket_request:
        for d in search(q):
            if conflict(d) and (
                q.upper() == d.id
                or norm(q) == norm(d.name_kk)
                or tokens(q) == tokens(d.name)
            ):
                return clarify(s, d)
        options = candidates(s, now, q)
        if (
            options
            and (len(options) == 1 or norm(options[0].name) == norm(q))
            and (not s.restaurant or options[0].restaurant == s.restaurant)
            and (s.target or immediate(options[0].restaurant, now, s.mode))
        ):
            return add(s, {options[0].id: count or 1})
    if (
        not q
        and (s.hot or (s.mild and s.budget and (meal_request or mild_request)))
        and not s.guests
    ):
        s.query = ""
        s.waiting = ""
        return recommend(s, "", now, ai_ok=bool(model))
    if not q and not s.guests and not s.cart:
        s.query = ""
        out = ask(
            s,
            "guests",
            "На сколько человек подобрать еду?",
            "Неше адамға тағам таңдайын?",
            [
                ("На одного", "Бір адам", "1"),
                ("На двоих", "Екі адам", "2"),
                ("На четверых", "Төрт адам", "4"),
            ],
        )
        out.text += food_note(s)
        out.ai_used = bool(model)
        return out
    if s.cart and p["budget"] and not q:
        out = basket(s)
        if totals(s)["minimum"] > s.budget:
            out.text = (
                tr(
                    "Сумма выше нового лимита. Измените корзину.\n",
                    "Сома жаңа шектен асты. Себетті өзгертіңіз.\n",
                )
                + out.text
            )
        return out
    s.waiting = ""
    s.query = q if len(q) <= 180 else ""
    full = not basket_request and bool(
        not q or (s.guests and s.guests > 1 and not s.cart)
    )
    out = recommend(
        s,
        q,
        now,
        full,
        info=bool(
            re.search(
                "состав|описани|курам|сипаттама|насколько остро|острот|острое ли|ащы ма",
                z,
            )
            or model
            and model.intent == "info"
        ),
        ai_ok=bool(model),
    )
    if (
        p["target"]
        and "сагат" in z
        and "ертен" in z
        and at(p["target"]) not in out.text
    ):
        out.text = (
            tr("Желаемое время · ", "Сұралған уақыт · ")
            + at(p["target"])
            + "\n"
            + out.text
        )
    if basket_request and out.cards and s.choices:
        out.text = (
            tr(
                "Уточните вариант по номеру. Пока ничего не добавил.\n",
                "Нұсқаны нөмірімен таңдаңыз. Әзірге себетке қоспадым.\n",
            )
            + out.text
        )
    if suggested and out.cards:
        labels = {
            "кофе": "кофе",
            "чай": "шай",
            "десерт": "десерт",
            "лимонад": "лимонад",
            "завтрак": "таңғы ас",
            "суп": "сорпа",
            "салат": "салат",
            "шашлык": "кәуап",
        }
        if q in labels:
            out.text = (
                tr(f"Мой вариант — {q}.\n", f"Ұсынысым — {labels[q]}.\n") + out.text
            )
    out.ai_used = bool(model)
    return out
