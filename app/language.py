import re
from datetime import timedelta

from .menu import (
    ALIASES,
    DISH_TYPES,
    MENU,
    PROTEIN_FAMILY,
    TITLES,
    detect_rest,
    norm,
    search,
)
from .rules import zone_of
from .translation import KK_FORMS, PAIRS, food_language, food_query

NUMBERS = dict(
    zip(
        "один одна одного одну двое двух двоих два две троих трое три четверо четверых четыре пять пятеро пятерых шесть шестеро семь семеро восемь девять десять двенадцать бир еки уш торт бес алты жети сегиз тогыз он".split(),
        [
            1,
            1,
            1,
            1,
            2,
            2,
            2,
            2,
            2,
            3,
            3,
            3,
            4,
            4,
            4,
            5,
            5,
            5,
            6,
            6,
            7,
            7,
            8,
            9,
            10,
            12,
            1,
            2,
            3,
            4,
            5,
            6,
            7,
            8,
            9,
            10,
        ],
    )
)


NUMBERS.update(
    {"одно": 1, "одной": 1, "обе": 2, "оба": 2, "четырех": 4, "одиннадцать": 11}
)


def numbered(s):
    s = re.sub(
        r"\bон (бир|еки|уш|торт|бес|алты|жети|сегиз|тогыз)\b",
        lambda m: str(10 + NUMBERS[m[1]]),
        s,
    )
    s = " ".join(str(NUMBERS.get(w, w)) for w in s.split())
    return re.sub(r"\b(\d+) (?:тыс\w*|к|мын)\b", lambda m: str(int(m[1]) * 1000), s)


def language(text, previous):
    s = norm(text)
    if s.startswith(("салеметсиз", "саламатсыз", "кайырлы ")):
        return "kk"
    if s.startswith(("хочу ", "покажите ", "мне ")) and s.endswith(" пожалуйста"):
        return "ru"
    if s in TITLES:
        dish = TITLES[s][0]
        if norm(dish.name) != norm(dish.name_kk):
            return "kk" if s == norm(dish.name_kk) else "ru"
    if re.search(r"[әғқңөұүіһ]|қаз", text.lower()) or re.search(
        r"\b(менде|менин|аллергиям|аллергиясы|жангак\w*|сутсиз|бар ма|усыныныз\w*|арзанырак|арзандау|татти|шайга|сергитетин|карным|ашты|сусын|шолдедим|сорпа|жегим|казакша|салем\w*|маган|бизге|биз|тамак|ас|адам\w*|керек|ащы|ашы|дейин|емес|барма|бар ма|тенгеге|бирдене|не бар|кос\w*|жеткиз\w*|растаймын|алгым|канша|кала|озим|себет\w*|жок|рахмет|иа|ия|болсын|тапсырыс\w*|бугин|ертең|ертен|болмайды|аламыз|бес|еки|бир)\b",
        s,
    ):
        return "kk"
    if re.search(
        r"\b(статус|где|стоимость|оплатить|сколько|оформи|замени|поменяй|убери|покажите|выбираю|верни|у меня|аллергия|непереносимость|не ем|содержит|орех\w*|молоко|избранное|запомни|состав|помоги|порекомендуй|мне|можно|пожалуйста|покажи|теперь|подешевле|подберите|нужен|дай|хочется|привет\w*|здравств\w*|хочу|хотим|нам|закаж\w*|человек|гостей|ру|русский|русски|достав\w*|добав\w*|нас|сколько|покажи|спасибо|самовывоз|город|сегодня|завтра|оплата|есть|да|нет|нужно|подтверждаю|без|остр\w*|корзина|оформить|отмени)\b",
        s,
    ):
        return "ru"
    return food_language(s) or previous


def req_time(text, now):
    s = norm(text)
    if re.search(r"через (?:полчаса|час)\b", s):
        return now + timedelta(minutes=30 if "полчаса" in s else 60)
    found = re.search(
        r"(?:через )?(\d+) (минут\w*|мин|час\w*|сагат\w*)(?: тан)?", numbered(s)
    )
    if found and not re.search(r"(?:в|к) \d+ час", s):
        return now.replace(second=0, microsecond=0) + timedelta(
            minutes=min(
                10080,
                int(found[1]) * (60 if found[2].startswith(("час", "саг")) else 1),
            )
        )
    tomorrow = bool(re.search(r"завтра\b|ертен\b", s))
    m = re.search(r"(?<!\d)([01]?\d|2[0-3])[:.]([0-5]\d)(?!\d)", text)
    if not m:
        m = re.search(r"(?:\bк |\bв |сагат )(\d|1\d|2[0-3])(?: (00))?\b", s)
    if m:
        return now.replace(
            hour=int(m[1]), minute=int(m[2] or 0), second=0, microsecond=0
        ) + timedelta(days=int(tomorrow))
    if tomorrow:
        return (now + timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
    if re.search(
        "ближайш|скорее|казир|жакын уакыт|сейчас|как можно быстр|предзаказ", s
    ):
        return now


# Normalize price expressions once for the budget, search and quantity parsers.
# Do not treat «2 адамға» (two guests) or «18-ге дейін» (time) as a price.
_KK_LIMIT = r"(?:дейин(?:ги)?|дейн|шейин(?:ги)?|аспайтын|аспасын)"


# Whisper often writes amounts in words, including «до трёх тысяч».
_THOUSANDS = dict(NUMBERS)
_THOUSANDS.update(
    {
        word: value
        for value, word in enumerate(
            [
                "одной",
                "двух",
                "трех",
                "четырех",
                "пяти",
                "шести",
                "семи",
                "восьми",
                "девяти",
                "десяти",
                "одиннадцати",
                "двенадцати",
            ],
            1,
        )
    }
)
_HUNDREDS = {
    word: n * 100
    for n, word in enumerate(
        [
            "сто",
            "двести",
            "триста",
            "четыреста",
            "пятьсот",
            "шестьсот",
            "семьсот",
            "восемьсот",
            "девятьсот",
        ],
        1,
    )
}
_HUNDREDS.update(
    {
        w + " жуз": NUMBERS[w] * 100
        for w in ["бир", "еки", "уш", "торт", "бес", "алты", "жети", "сегиз", "тогыз"]
    }
)
_SPOKEN_AMOUNT = re.compile(
    r"\b(" + "|".join(_THOUSANDS) + r"|\d{1,2}) (?:тысяч[аиу]?|мын)"
    r"(?: (" + "|".join(_HUNDREDS) + r"))?\b"
)


def _amount(match):
    unit = match[1]
    count = int(unit) if unit.isdigit() else _THOUSANDS[unit]
    return str(count * 1000 + _HUNDREDS.get(match[2], 0)) + " тенге"


def price_text(text):
    text = re.sub(r"(?<=\d)\s+(?=\d{3}(?!\d))", "", text)
    s = norm(text.replace("₸", " тг "))
    # Spoken numerals and vessel names are sometimes transcribed as one word.
    s = re.sub(
        r"\b(бир|еки|уш|торт|бес|алты|жети|сегиз|тогыз|\d+) ?(?:кесе|гесе)\b",
        r"\1 кесе",
        s,
    )
    s = re.sub(
        r"\b(бир|еки|уш|торт|бес|алты|жети|сегиз|тогыз|\d+) ?ста[кг]ан\b",
        r"\1 стакан",
        s,
    )
    s = re.sub(r"(?<=\d)(?=тг|т\b|к\b|тенге|мын)", " ", s)
    s = re.sub(r"\bтенгеги\b", "тенге", s)
    s = re.sub(r"\b(?:тг|тенге) ?(?:ге|га|ден|дан)\b", "тенге", s)
    s = re.sub(r"\bмын(?:га|нан)\b", "мын тенге", s)
    s = re.sub(
        r"\bтысяч[иу]? (за) (\w+)\b",
        lambda m: (
            f"{m[1]} {m[2]} тысяч" if m[2] in _THOUSANDS or m[2].isdigit() else m[0]
        ),
        s,
    )
    s = _SPOKEN_AMOUNT.sub(_amount, s)
    s = re.sub(r"\bтенге тенге\b", "тенге", s)
    # «3000 ға дейін», «3000-ға дейін», «3000ға дейін» and «3000 дейін».
    s = re.sub(
        rf"\b(\d{{3,}})(?: ?(?:га|ге|ка|ке|нан|нен|дан|ден)\b|(?= {_KK_LIMIT}\b))",
        r"\1 тенге",
        s,
    )
    return " ".join(re.sub(rf"\b{_KK_LIMIT}\b", " ", s).split())


def parameters(text, state, now):
    s = price_text(text)
    s = re.sub(r"\b(\d+)(адам\w*|чел\w*|мин\w*|шт)\b", r"\1 \2", s)
    t = numbered(s)
    guests = re.search(
        r"(?:нас |на |для |накорм\w* |биз )([0-9]{1,3})(?!\d| тенге| тг| т\b)|\b(\d+) (?:адам\w*|персон\w*|чел\w*|гост\w*|друз\w*)",
        t,
    )
    if not guests:
        guests = re.search(r"\b(\d{1,3}) (?:кисиге|киси|адамбыз|жанга)\b", t)
    if not guests and (
        state.waiting == "guests" or re.search(r"\b(двоих|троих|трое|двое|пятеро)\b", s)
    ):
        guests = re.fullmatch(r"(\d+)", t)
    budget = re.search(
        r"(?:бюджет\w* |до |по |на сумму |не более |не дороже |не больше |в пределах |максимум |уложи\w* в |за |шегинде |лимит |на )(\d{3,})\b|\b(\d+) (?:тг|тенге\w*|т\b)",
        t,
    )
    if not budget:
        budget = re.search(r"(?:до |лимит |бюджет |за )(\d{1,2})\b(?! (?:мин|час))", t)
    if not budget:
        budget = (
            re.search(r"\b(\d{3,})\b", t)
            if "₸" in text
            or "мын" in s
            or "тыс" in s
            or re.search(r"\dк\b", text.lower())
            else None
        )

    def num(m):
        return int(next(x for x in m.groups() if x is not None)) if m else None

    mode = (
        "pickup"
        if re.search(
            "самовывоз|заберу|озим алып|озим аламын|озим алам|озим келип|алып кет|сам забер",
            s,
        )
        else "delivery"
        if re.search(r"достав|привез|курьер|жеткиз|апарып бер", s)
        else None
    )
    pay = (
        "kaspi"
        if re.search("каспи|kaspi", s)
        else "cash"
        if re.search(r"налич|\bнал\b|колма кол", s)
        else "card"
        if re.search(r"картой|картамен|терминал|безнал", s)
        else None
    )
    mood = next(
        (
            v
            for k, v in [
                ("офис|обед|туски", "office"),
                ("рождени|мереке|праздни|туган кун", "party"),
                ("легк|женил", "light"),
                ("сытн|голод|тойымды|карным (?:катты )?аш", "hearty"),
            ]
            if re.search(k, s)
        ),
        None,
    )
    cuisine = next(
        (
            k
            for k in [
                "турец",
                "паназиат",
                "азиат",
                "восточ",
                "халал",
                "семейн",
                "европ",
                "казах",
                "пекар",
                "кофейн",
                "фастфуд",
            ]
            if k in s
        ),
        None,
    )
    if "казак " in s or "национальн" in s:
        cuisine = "казах"
    if "отбас" in s:
        cuisine = "семейн"
    return dict(
        guests=num(guests),
        budget=num(budget),
        mode=mode,
        pay=pay,
        target=req_time(text, now),
        zone=zone_of(s),
        rest=detect_rest(text),
        mood=mood,
        cuisine=cuisine,
    )


def restricted(s):
    return bool(
        re.search(
            r"\b(?:анафилак\w*|диатез|алерг\w*|жакпайды|жеуге болмайды|коса корме|жарамайды|шыдамаймын)\b",
            s,
        )
        or (
            re.search(
                r"\b(?:орех\w*|арахис\w*|жангак\w*|фундук\w*|молок\w*|молоч\w*|миндал\w*|фисташ\w*|кешью|яйц\w*|яиц|сливки|сут|соя|соев\w*|кунжут\w*|жумыртка\w*|мед|меда|медом|бал|балмен|рыб\w*|балык\w*|кревет\w*|асшаян\w*|морепродукт\w*|горчиц\w*|бадам|жержангак|грецк\w*|аллерген\w*)\b",
                s,
            )
            and re.search(
                r"\b(?:содерж\w*|есть ли|там есть|в нем|в них|в ней|в этом|в этом блюде|в составе|туда добав\w*|присутств\w*|бар екен|жок па|есть$|нет$|как насчет|косыла ма|болуы мумкин бе|бар ма|барма|курамында|нет ли|косылган ба|можно ли|не добав\w*)\b",
                s,
            )
        )
        or any(w.endswith(("сыз", "сиз")) and w[:-3] in KK_FORMS for w in s.split())
        or re.search(
            r"аллерг|неперенос|веган|вегетар|лакто[зс]|целиаки|глютен|нельзя|не ем|не употребляю|не добавляй|не клади|не класть|не переношу|болмайды|коспа|жемеймин|\bсутсиз|\bетсиз|жумырткасыз|жанга[кг]сыз|\bисключ\w* |\bбез (?!комментари|доставки|сдачи|дополн|лимита|ограничен|бюджета|напитк|десерт|остр|них|добавок)\w+",
            s,
        )
    )


def quantity(s):
    t = numbered(price_text(s))
    t = re.sub(r"\b\d+ (?:тг|т|тенге\w*)\b", "", t).strip()
    m = re.search(
        r"\b(\d+) (?:шт\w*|порц\w*|дана|кесе|шыны|стакан\w*|чаш\w*|кружк\w*)|(?:добав\w*|закаж\w*|полож\w*|беру|еще|убер\w*|сделай|кос) (?:мне |еще )?(\d+)\b|^(\d+) (?!адам|чел|тенг|тг|мин)",
        t,
    )
    return int(next(x for x in m.groups() if x)) if m else None


STOP = set(
    """необычного желательно неострого необычное фастфуд паназия национальную национальная казак жолдастарга ащысыз ауру описание опиши расскажи ингредиенты чего состоит сипаттама поострее острого острую то подберите через привет здравствуйте посоветуешь посоветуете порекомендуете ұсынасыз компанияга коп мне бы хочу хочется хотим мне нам пожалуйста можно надо нужно нужна нужен есть ли у вас покажи есть заказать закажите закажи положи добавь добавьте давай дайте возьму беру купи убери удали еще сколько стоит стоят какая цена цены стоимость из для лучше вкусное вкусного вкусный вкусную самое недорого недорогой недорогое дешевое дешевый что чтонибудь нибудь одно что-то любое любой любую предложи выбери подбери посоветуй порекомендуй покушать поесть кушать накормить накорми нас меню еда еды еду блюдо блюда блюд основное основных основного горячее человек человека людей чел гостей персон порцию порций порции порция шт штуки штук штучки бюджет до за на тг т тенге лимит и или как насчет в ресторане ресторана ресторан у где какой варианты обед офисный ужин кун туган день рождения компанию компании быстрый заказ сегодня завтра самовывоз доставкой доставка доставку сейчас к часов часа время привезите сделай классное вкусно недорого срочно состав входит острый острая острое неострое не острые есть есть хороший посмотреть дай какие какие-нибудь покажите хочу-ка салем кандай маган бизге адамга адам адамбыз бирдене тамак керек ащы емес барма бар ма тенгеге тенге арзан кандай дәмді дамди бер берши жане кос косшы не дана аламын тапсырыс тамакты неше канша турган жумсак осы алайык бирдеме на двоих троих двое на семью вкусненькое бы из по со с а й а также вкусный хочу""".split()
)


STOP.update(
    """жегим ишким алгым келеди еди бериниз беринизши корсет корсетши
    корсетиниз усын усыныз кандайсы баршы ба ме бе па пе багасы багасын багалары
    каншадан турады туратыны курамы курамын курамында неден тагам тагамдар
    тагамдарды тамактар жасалган косылган берилетин косып отиниш бересиз бе
    бола болады болсын сиздерде сизде сендерде сенде мазирде мазир алып таста
    бере аласыз аласыздар кеп тур мен менин пен бен оны косыныз косынызшы екен бармыз туру керекши
    тагамдары тагамдарыныз нелер жасалады жесем жеймин алайын болама
    ашы ашысыз усыныныз усыншы усынасыз усынасын усынсаныз усынасындар
    ас бирнарсе болганын калаймын усына аласын аласыздарма болмасын
    теперь тогда давайте пожалуйста пж плиз плз пжлста можно бы кстати покажешь
    ал енди мага маган усынынызшы усынызшы бересизши керекпин керекеди берш беринизши бериндерши керекши барсынба бармыз бола
    самый самая самое подешевле дешевле чашечку чашечка чашечки чашечек
    кесе кеседен шыны стакан стакана стаканов чашка чашку чашки чашек
    кружка кружку кружки кружек стаканчик стаканчика кесеге стаканга
    почем составе приготовленные содержащие острого острых острой""".split()
)


STOP.update(
    "я одну только пожалуйста ровно пжл давай стоимость стоит мне нам своим алуга алсам алсак болады бериниздерши каншага бул озиме сонымен".split()
)


def requested_title(text):
    """Recognize the whole catalog name before interpreting its numbers and conjunctions."""
    z = norm(text)
    if z in TITLES:
        return z
    lead = r"^(?:(?:я|а|мне|нам|хочу|хотим|можно|пожалуйста|покажите|покажи|дайте|цена|сколько стоит|маган|бизге|отиниш) )+"
    tail = r"(?: (?:пожалуйста|есть ли|керек|керек еди|бар ма|барма|канша турады|беринизши|бериниз|корсетиниз|багасы канша|хочу))+$"
    for candidate in (
        re.sub(lead, "", z),
        re.sub(tail, "", z),
        re.sub(tail, "", re.sub(lead, "", z)),
    ):
        if candidate in TITLES:
            return candidate
    return ""


# Search-only spelling variants. Keep the original utterance intact for
# allergies, translation, cart commands, and the literal menu title lookup.
_FOOD_FORMS = {
    "шашлык": "шашлычок шашлычка шашлычков шашлычек шашлыкты шашлыгы шашлыкка шашлыктан шашлик шашлк шошлык кауабын кауабынан",
    "баранина": "барашка барашек баранья бараньи бараньей бараньих баранин баранини баринина баринины бараниы боранины баранны баранинын баранинадан",
    "говядина": "говяжье говяжьего говяжьей говяжью говяжьем говяжим говяжего говяжих говядин говидины",
    "курица": "куриную куриной курицой куры курятиной курятина курятины цыпленка",
    "конина": "конского конин",
    "ягненок": "ягненком ягнятины ягнятина",
    "плов": "пловчика плову плофа",
    "донер": "донером донеру шаурму шаурмы",
    "суп": "супчика супчику",
    "рыба": "рыбную рыбной",
    "семга": "семгу семгой",
    "форель": "форелью форели",
    "тунец": "тунцом тунца",
    "картофель": "картофелем картошечкой",
    "нут": "нутом нута",
    "изюм": "изюмом изюма",
    "чеснок": "чесноком чеснока",
    "зелень": "зеленью зелени",
    "мангал": "мангале мангала",
}
_FORM = {norm(w): k for k, words in _FOOD_FORMS.items() for w in words.split()}
_SMALL_TALK = frozenset(
    """очень прям прямо именно просто реально дико капец ужасно сильно жутко
    проголодался проголодалась проголодались хотелось хотел хотела хотели
    желаю любишь люблю посоветуйте подскажите подскажи
    скажи скажите найдите найди предложите подберешь предлагаешь предлагаете например вообще возьми
    же пожалуй покушал перекусить перекус но тебя вас скажем если
    сочный сочную сочного сочные сочных аппетитный вкуснейший
    можете можешь чего чегонибудь найдется найдутся
    все таки точно обязательно конкретно вариант
    такую такое таких тут там типа спасибо заранее вот
    катты оте карным карнымыз ашты аштым ашып калды отырмын ашпын ашыктым
    шырынды нагыз тек гана маганшы келип турмын жейин
    рахмет корсетинизши бересиздер бармы екен аташы сураймын ше бирак""".split()
)


def query_of(text):
    code = re.search(r"\bmk\d+\b", text, re.IGNORECASE)
    if code:
        return code[0].upper()
    original = requested_title(text)
    if original:
        # Preserve exact names (including numbers) and all dishes sharing a translation.
        names = {norm(d.name) for d in TITLES[original]}
        return names.pop() if len(names) == 1 else original
    s = " " + price_text(text) + " "
    s = re.sub(
        r"^ (?:а |ал )?(?:если |если бюджет |егер )(?=(?:до |за |на )?\d)", " ", s
    )
    s = re.sub(
        r"^ (?:нет|давай лучше|тогда лучше|лучше|бюджет теперь) (?=(?:до |на |лимит |бюджет )?\d{3,})",
        " ",
        s,
    )
    s = re.sub(
        r"\b(?:салеметсиз(?:дер)? бе|саламатсыз(?:дар)? ба|кайырлы (?:кун|кеш|тан)|добрый (?:вечер|день)|доброе утро)\b",
        " ",
        s,
    )
    s = re.sub(
        r"\b(?:маган|баган|маран|моган|хазакша)\b(?= .*?(?:керек|кере|берин|кери)\b)",
        " ",
        s,
    )
    s = re.sub(r"\bкесе кушай\b", "кесе шай", s)
    s = (
        re.sub(r"\b(?:кере|кери|кели|беринши|бериниши|беринизшы)\b", " ", s)
        if re.search(r"\b(?:маган|баган|кесе|сорпа|шай|курыш|куриш|палау)\b", s)
        else s
    )
    s = re.sub(r"\b(?:ен арзан|арзанырак|арзандау)\b", " ", s)
    s = re.sub(r"\b(?:кисиге|киси|адамбыз|жанга)\b", " ", s)
    s = re.sub(r"\b(?:в |до |к |сагат )?\d{1,2} \d{2}\b", " ", s)
    s = re.sub(
        r"\b(?:нур ?сити|келешек|заречн\w*|кала сырты\w*|пригород\w*|городу|городе|город|курьер\w*|жеткиз\w*|жеткизу|шамасында|тысяч\w*|тыс|мын|теңге|тенге\w*|тг|адам\w*|казакша)\b",
        " ",
        s,
    )
    s = (
        re.sub(r"\bторт\b(?! адам| киси)", "тортик", s)
        if "төрт" not in text.lower() and "торт адам" not in norm(text)
        else s
    )
    for alias, r in ALIASES:
        s = s.replace(" " + alias + " ", " ")
    s = re.sub(
        r"\bне остр\w*|\bбез остр\w*|\bащы емес|\bне ашы|\bне слишком|\bна вынос|\bс собой",
        "",
        s,
    )
    s = re.sub(
        r"\b(?:не дороже|не больше|не более|максимум|в пределах|уложи\w* в)(?= \d)",
        " ",
        s,
    )
    s = re.sub(
        r"\b(?:после работы|после тренировки|сегодня весь день|весь день|давно не ел[аи]?|вчера заказывал[аи]?|я бы съел[аи]?|как насчет|я (?:же )?(?:просил[аи]?|говорил[аи]?)|не предлагай(?:те)?)\b",
        " ",
        s,
    )
    s = re.sub(
        r"\b(кой|сиыр|тауык|жылкы)(?:дын|тын|нын)? (?:етинен|етин|ети|етимен|етти|ет)\b",
        r"\1 ети",
        s,
    )
    s = re.sub(
        r"\b(?:барань\w*|говяж\w*|курин\w*|конск\w*) мяс[оау]\b",
        lambda m: m[0].split()[0],
        s,
    )
    words = [
        w
        for w in numbered(
            re.sub(r"\bторт\b", "тортик", food_query(s))
            if "төрт" not in text.lower()
            else food_query(s)
        ).split()
        if w not in STOP
        and not w.isdigit()
        and not re.search(
            r"^\d+(?:к|тг|шт|адам\w*)$|^(?:накорм|порекоменду|вкусн|бюджет|компан|семейн|турец|казах|восточ|европ|паназиат|азиат|халал|кухн|сытн|легк|голод|человек|минут|достав|заказа|состав|молоч|количеств|скольк|заведен|предзаказ)",
            w,
        )
    ]
    words = [_FORM.get(w, w) for w in words]
    # A standalone «Қарным ашты» is still an intent for the local model.
    # In a longer request, only strip conversational words, never food terms.
    if not (set(words) & {"карным", "карнымыз", "ашты", "аштым"}) or any(
        w in DISH_TYPES or w in PROTEIN_FAMILY or w in ("рис", "картофель")
        for w in words
    ):
        words = [w for w in words if w not in _SMALL_TALK]
    return " ".join(words).replace("тортик", "торт")


def lookup(text):
    q = query_of(text)
    if not q:
        return "", []
    return q, search(q)


# Translation requests are read-only. A dish name or an ingredient is looked up
# exactly, never sent through fuzzy matching or interpreted as an order.
_TRANSLATE = re.compile(
    r"\b(?:переведи(?:те)?|перевести|перевод|переводится|что значит|что означает|"
    r"что такое|аудар(?:шы|ып бер(?:ши)?|ма(?:сы|ны)?|ыныз(?:шы)?)?|калай айтылады|деген не)\b"
)
_TARGET = re.compile(
    r"\b(?:(?:на |по )?(?:казахск(?:ий|ом|и)|русск(?:ий|ом|и))(?: язык[е]?)?"
    r"|казакша(?:га)?|орысша(?:га)?|(?:казак|орыс) тилин[де]е?)\b"
)
_FILLER = re.compile(
    r"\b(?:как будет|как сказать|как называть|как|будет|слово|пожалуйста|это|"
    r"калай болады|калай|болады|деген соз|созин|созинин|отиниш|а|"
    r"с (?:русского|казахского)(?: языка)?|(?:казак|орыс) тилинен)\b"
)


def _translate_term(term, target):
    pair = PAIRS.get(term)
    if not pair:
        dishes = TITLES.get(term)
        if term.upper() in MENU:
            dishes = [MENU[term.upper()]]
        if not dishes:
            return None
        pair = (dishes[0].name, dishes[0].name_kk)
    ru, kk = pair
    if target:
        to_kk = "казак" in target[0] or "казах" in target[0]
    else:
        to_kk = term == norm(ru) or (term != norm(kk) and food_language(term) != "kk")
    return f"«{ru}» → «{kk}»" if to_kk else f"«{kk}» → «{ru}»"


def _translation_term(text):
    term = " ".join(_TRANSLATE.sub(" ", norm(text)).split())
    if term in TITLES:
        return term
    return " ".join(_FILLER.sub(" ", _TARGET.sub(" ", term)).split())


def translation_request(text, previous_query, lang):
    s = norm(text)
    target = _TARGET.search(s)
    explicit = _TRANSLATE.search(s)
    if not explicit and not target:
        return None
    # Do not interpret a dish like «Сладости к чаю по-казахски» as a command.
    if s in TITLES:
        return None
    term = _translation_term(text)
    if term == " ".join(_TRANSLATE.sub(" ", s).split()):
        target = None
    result = _translate_term(term or norm(previous_query), target)
    if result:
        return result
    if not explicit and not re.search(r"\b(как|калай)\b", s):
        return None
    # Try a full name before splitting lists: «Пицца и наггетсы» is one dish.
    parts = re.split(r"[,;\n]|\s+(?:и|мен|пен|бен|және|жане)\s+", text, flags=re.I)
    if 1 < len(parts) <= 10:
        rows = [_translate_term(_translation_term(part), target) for part in parts]
        if all(rows):
            return "\n".join(rows)
    return (
        "Мәзірден дәл аудармасын таппадым. Тағамның атауын немесе ID нөмірін жазыңыз."
        if language(text, lang) == "kk"
        else "Не нашёл точного перевода в меню. Напишите название блюда или его ID."
    )
