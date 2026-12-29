"""Search hints only. Never use a missing hint to infer that food is safe."""

import re

PATTERNS = {
    "курица": r"куриц|курин|цыпл|чикен|chicken",
    "говядина": r"говяд|говяж|телят|\bbeef\b",
    "баранина": r"барани|барань|ягнен",
    "конина": r"конин|конины|кониной",
    "рыба": r"семг|лосос|сазан|форел|судак|осетр|рыб|тунец|тунц",
    "морепродукты": r"кревет|морепродукт|кальмар|мидии|осьминог",
}


def tags(text):
    return {
        k for k, p in PATTERNS.items() if re.search(p, text.lower().replace("ё", "е"))
    }


def conflict(d):
    a, b = tags(d.name), tags(d.description)
    if a and b and not a & b:
        return True
    for title, other in [
        ("фетучини кефте", "альфредо"),
        ("пунш ягодный", "мохито"),
        ("токио дрим", "кимчи бейз"),
    ]:
        if title in d.name.lower() and other in d.description.lower():
            return True
    return False


def mentioned_ingredients(source):
    # Serving suggestions ("гарнир к рыбе") are not ingredients.
    return re.split(
        r"\b(?:пара к |гарнир к |сочетается с |дополнение к |подходит к |подать к )",
        source,
        flags=re.I,
    )[0]


def hints(d):
    return (
        []
        if conflict(d)
        else sorted(
            tags(d.name) | tags(mentioned_ingredients(d.composition or d.description))
        )
    )


def heat_note(d, kk=False):
    if kk:
        label = (
            "Ащы"
            if d.spiciness == "острое"
            else "Ащы емес"
            if d.spiciness == "неострое"
            else "Белгісіз"
        )
        if "острым пер" in d.spiciness_note:
            label += ". Қасына ащы бұрыш беріледі"
        elif "пикант" in d.spiciness_note:
            label += ". Дәмі сәл ащы болуы мүмкін"
        return label + ". Асүй растаған жоқ."
    return (
        (d.spiciness or "нет отметки").capitalize()
        + (". " + d.spiciness_note.capitalize() if d.spiciness_note else "")
        + ". Кухня не подтверждала."
    )
