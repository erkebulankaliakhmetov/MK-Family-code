"""Небольшая обученная сеть. Для запуска достаточно стандартной библиотеки Python."""

import json
import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

from .translation import FOLD, WORDS
from .translation import norm as normalize

PATH = Path(__file__).with_name("food_net.json")


def features(text):
    # Одинаковая обработка на обучении и при запуске. Пробелы отмечают границы слов.
    for word in re.findall("[а-яa-z]{2,}", text.lower().translate(FOLD)):
        padded = " " + word + " "
        for n in (3, 4, 5):
            for i in range(len(padded) - n + 1):
                yield padded[i : i + n]


@lru_cache(maxsize=1)
def weights():
    return json.loads(PATH.read_text(encoding="utf-8"))


def predict(text):
    # A known food outside the trained intent classes is not an implicit request.
    net = weights()
    food = WORDS.get(normalize(text))
    if food:
        return food if food in net["classes"] else None
    counts = Counter(features(text))
    known = {net["vocab"][w]: n for w, n in counts.items() if w in net["vocab"]}
    # Если словарь слабо покрывает запрос, лучше оставить обычный поиск.
    if len(known) < 6 or len(known) < 0.42 * len(counts):
        return None
    x = {i: v * net["idf"][i] for i, v in known.items()}
    norm = math.sqrt(sum(v * v for v in x.values()))
    hidden = net["b1"].copy()
    for i, v in x.items():
        for j, w in enumerate(net["w1"][i]):
            hidden[j] += w * v / norm
    # ReLU и softmax. Сеть выбирает лишь смысл запроса, у неё нет доступа к заказу.
    logits = net["b2"].copy()
    for v, row in zip(hidden, net["w2"]):
        if v > 0:
            for j, w in enumerate(row):
                logits[j] += w * v
    best = max(logits)
    label = net["classes"][logits.index(best)]
    score = 1 / sum(math.exp(v - best) for v in logits)
    return label if score >= 0.70 and label != "other" else None
