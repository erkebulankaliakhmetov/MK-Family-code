"""Local RU/KK decoding. Keep the winning transcript intact, never guess an order."""

import re
from math import isfinite

from rapidfuzz.distance import Levenshtein

from .language import NUMBERS, numbered
from .menu import ALIASES, TITLES
from .security import card_data
from .translation import WORDS, norm

# These are evidence for a short utterance, not substitutions or model prompts.
MENU_WORDS = set(WORDS) | {
    word
    for term in (*TITLES, *(a for a, _ in ALIASES))
    for word in term.split()
    if len(word) >= 3
}
CONTEXT = (
    set(
        norm("""
    здравствуйте привет добрый день вечер доброе утро спасибо пожалуйста
    хочу хочется можно есть вас мне нужно надо нам посоветуйте покажи
    покажите меню заказать закажи добавь добавьте убери убрать удали
    положи оформи оформить корзина корзину заказ заказа отмена отменить
    порция порции порций человек человека двоих троих компанию
    аллергия аллергии аллергик арахис орехи молоко непереносимость аллерген
    аллергиям жаңғақ аллергиясы болмайды сүтсіз жержаңғақ қоспа жемеймін
    острое неострое острый острая сладкое сытное вкусное горячее еда
    еду поесть перекусить обед ужин завтрак без мяса сахара аллергия
    сколько стоит цена переведи казахски русский языке казахском
    тенге тысяч тысячи тысячу дешевле недорого бюджет
    дай помоги голоден голодна кушать нужен хочу перевод переводится
    состав ингредиенты помогите сашими хинкали город пригород заречный нур сити келешек
    доставка доставить адрес улица дом квартира подъезд этаж район микрорайон
    самовывоз самовывозом сам сегодня завтра сейчас оплата картой наличными
    оператор статус готово нет да верно подтверждаю подтвердить
    сәлем сәлеметсіз саламатсыз қайырлы таң күн кеш рақмет рахмет
    маған бізге сізде бар барма керек қажет алайын аламын аламыз жегім
    келеді ішкім беріңіз берші бересіз бола болады ба қанша тұрады
    мәзір көрсет ұсыныңыз тағам тағамдар ас тамақ тамақты жеуге ішетін
    ащы ащысыз ыстық тәтті дәмді ет етсіз қантсыз тойымды арзан
    шай шәй палау қос қосыңыз қосшы алып таста себет себетке тапсырыс
    бергім рәсімдеу жеткізу жеткізіп алу кетемін өзім мекенжай көше
    көшесі үй пәтер аудан қазір бүгін ертең төлем қолма қол картамен
    дейін теңге теңгеге мың адам адамға кісі кісіге порциядан
    қазақша орысша аудар дұрыс иә жоқ растаймын растау қала қалаға қалада ауыл мекенжайым
""").split()
    )
    | NUMBERS.keys()
)

# Used only to re-decode a doubtful single word. Never supply an example order,
# price, quantity or a complete phrase that could leak into a transcription.
HINTS = {
    "kk": "Балық, ет, сорпа, күріш, палау, тауық, картоп, салат, манты, шай, кофе, су, шырын, сусын, ащы, тағам, тамақ, теңге, керек.",
    "ru": "Рыба, мясо, суп, рис, плов, курица, картофель, салат, манты, чай, кофе, вода, сок, напитки, острое, еда, тенге.",
}

VAD = {
    "threshold": 0.3,
    "min_speech_duration_ms": 120,
    "min_silence_duration_ms": 600,
    "speech_pad_ms": 300,
}


def score(text, segments):
    words = norm(text).split()
    if not words or len(text) > 850:
        return None
    if len(words) >= 3 and len(set(words)) * 2 < len(words):
        return None
    # ASR sometimes fills trailing silence with inflected repeats of one item.
    if len(words) <= 4:
        items = [
            WORDS.get(w, w) for w in words if w not in {"в", "и", "с", "мен", "жане"}
        ]
        if len(items) > 1 and items[0] in WORDS and len(set(items)) == 1:
            return None
    if re.search(r"\b(\w+)(?: \1){2,}\b", norm(text)):
        return None
    if any(
        t in norm(text)
        for t in (
            "продолжение следует",
            "спасибо за просмотр",
            "редактор субтитров",
            "назарларынызга рахмет",
        )
    ):
        return None
    total, weight = 0.0, 0
    for part in segments:
        if not part.text.strip():
            continue
        logp, silence = part.avg_logprob, part.no_speech_prob
        if not (isfinite(logp) and isfinite(silence)) or logp < -1 or silence > 0.75:
            return None
        length = len(part.text.strip())
        total += length * (logp - 0.45 * silence)
        weight += length
    if not weight:
        return None
    hits = sum(w in MENU_WORDS or w in CONTEXT or w.isdecimal() for w in words)
    if len(words) <= 6 and not hits:
        # Short, unsupported guesses are especially common when the language is wrong.
        return None
    confidence = total / weight
    if confidence < -0.8 and hits * 2 < len(words):
        return None
    # Prefer an explicit food or allergy mention to near-homophones in another language.
    diet = any(
        w.startswith(("аллерг", "алерг", "неперенос", "анафилак")) for w in words
    )
    food = any(w in WORDS for w in words)
    return (
        confidence
        + 0.35 * hits / len(words)
        + 0.12 * (norm(text) in TITLES)
        + 0.22 * diet
        + 0.09 * food
    )


def decode(model, audio, code, **options):
    stream, _ = model.transcribe(
        audio,
        language=code,
        task="transcribe",
        beam_size=4,
        temperature=0.0,
        condition_on_previous_text=False,
        without_timestamps=True,
        vad_filter=True,
        vad_parameters=VAD.copy(),
        **options,
    )
    parts = list(stream)
    text = " ".join(s.text.strip() for s in parts if s.text.strip())
    return text, parts


# Restrict a second decoding to plausible dish names in short Kazakh speech.
# The hint is a vocabulary, with no amounts, imperative or sample order.
KK_HINT = "Шай, су, кофе, шырын, айран, кола, сорпа, ет, палау, күріш, донер, пицца, бургер, балық, тауық, салат, картоп, манты, ащы, тамақ, теңге, керек, кесе, стақан, беріңізші."
KK_FOODS = {w for w in norm(KK_HINT).split() if w in WORDS and len(w) >= 4}
# Endings already handled by the Kazakh query parser. Opus recordings can
# cause a dish and a request word to be recognized as one unfamiliar word.
KK_REQUEST_ENDINGS = ("керек", "кере", "кери", "кели", "берши", "беринизши")
GUARD = re.compile(
    r"аллер|алер|анафилак|неперенос|сыз\b|сиз\b|емес|болмайды|коспа|ащы|\b(?:нет|не|без|жок|ашы)\b"
)


def close_food(old, new):
    if old in WORDS:
        return WORDS[old] == WORDS[new]
    if len(old) < 4 or not old.isalpha():
        return False
    distance = Levenshtein.distance(old, new, score_cutoff=2)
    consonants = lambda w: re.sub("[аеиоуыэюя]", "", w)
    return distance == 1 or (distance == 2 and consonants(old) == consonants(new))


def close_request(word, food, ending):
    return (
        word not in WORDS
        and word not in CONTEXT
        and food in KK_FOODS
        and ending in KK_REQUEST_ENDINGS
        and len(word) >= len(food) + len(ending) - 2
        and close_food(word, food + ending)
    )


def need_kk_retry(text, parts):
    words = norm(text).split()
    return (
        len(parts) == 1
        and 2 <= len(words) <= 10
        and parts[0].avg_logprob > -0.7
        and parts[0].no_speech_prob < 0.25
        and re.search("[қғәіңұүө]", text.lower())
        and not GUARD.search(norm(text))
        and any(
            w not in CONTEXT
            and w not in WORDS
            and any(
                (w.startswith(food) and len(w) > len(food))
                or close_food(w, food)
                or (
                    w == words[-1]
                    and any(close_request(w, food, end) for end in KK_REQUEST_ENDINGS)
                )
                for food in KK_FOODS
            )
            for w in words
        )
    )


def equivalent_retry(first, second):
    # Never change a number, introduce a new item or remove negation.
    if GUARD.search(norm(first)) or GUARD.search(norm(second)):
        return False
    before = numbered(norm(first)).split()
    after = numbered(norm(second)).split()
    if not KK_FOODS.intersection(after):
        return False
    # Accept only the actual second transcript, with an unchanged prefix.
    # The caller also requires better confidence and a single speech segment.
    if (
        len(before) >= 2
        and len(after) == len(before) + 1
        and before[:-1] == after[:-2]
        and close_request(before[-1], after[-2], after[-1])
    ):
        return True
    if "".join(before) == "".join(after) and len(after) > len(before):
        return [w for w in before if w.isdecimal()] == [
            w for w in after if w.isdecimal()
        ]
    return len(before) == len(after) and all(
        a == b or (b in KK_FOODS and close_food(a, b)) for a, b in zip(before, after)
    )


def recognize(model, audio, language):
    best_text = None
    best_score = float("-inf")
    retry = None
    for code in ("kk", "ru") if language == "auto" else (language,):
        text, parts = decode(model, audio, code)
        if card_data(text):
            return None
        value = score(text, parts)
        if code == "kk" and need_kk_retry(text, parts):
            newer, segments = decode(model, audio, code, hotwords=KK_HINT)
            if card_data(newer):
                return None
            quality = score(newer, segments)
            if (
                quality is not None
                and len(segments) == 1
                and equivalent_retry(text, newer)
                and (quality > (value if value is not None else float("-inf")))
                and segments[0].avg_logprob
                >= parts[0].avg_logprob - (0.05 if value is None else 0)
            ):
                text, parts, value = newer, segments, quality
        if value is not None:
            if value > best_score:
                best_text, best_score = text, value
            continue
        word = norm(text)
        if (
            len(parts) == 1
            and 4 <= len(word) <= 15
            and word.isalpha()
            and parts[0].no_speech_prob < 0.4
            and parts[0].avg_logprob > -0.9
            and word not in MENU_WORDS
        ):
            similar = {
                w
                for w in norm(HINTS[code]).split()
                if w in WORDS and Levenshtein.distance(word, w, score_cutoff=1) == 1
            }
            if similar and (not retry or parts[0].avg_logprob > retry[0]):
                retry = parts[0].avg_logprob, code, similar

    # A dictionary match alone is insufficient. Require a fresh recognition
    # of just that word, with better acoustic confidence. No text replacement.
    if best_text is None and retry:
        previous, code, similar = retry
        text, parts = decode(model, audio, code, hotwords=HINTS[code])
        if (
            norm(text) in similar
            and len(parts) == 1
            and not card_data(text)
            and parts[0].avg_logprob > previous
            and score(text, parts) is not None
        ):
            return text.rstrip(",")
    return best_text
