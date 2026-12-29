"""Resolve explicit lists against the menu, with no cart mutations."""

import re
from heapq import heappop, heappush

from .ingredients import conflict
from .language import numbered, price_text, query_of, requested_title
from .menu import norm, search
from .recommend import candidates
from .rules import totals

JOIN = re.compile(r"\s+(?:и|және|жане|мен|пен|бен|плюс)\s+|\s*[,;+]\s*", re.I)


def parse_list(text):
    if requested_title(text):
        return []
    text = re.sub(r"\b(?:без остр\w*|не ?остр\w*|а[щш]ы емес)\b", "", text, flags=re.I)
    if re.search(
        r"\b(?:или|немесе|либо|состав|курам\w*|убери|без|не|кроме)\b", norm(text)
    ):
        return []
    parts = JOIN.split(text)
    if not 2 <= len(parts) <= 7:
        return []
    wanted = []
    for part in parts:
        q = query_of(part)
        if not q:
            continue
        if not search(q):
            # Refuse partial orders when the user names a missing item.
            if (
                len(parts) == 2
                and "," in text
                and not re.search(r"\s(?:и|және|мен|пен|бен|жане)\s", text, re.I)
            ):
                return []
            if q in ("напиток", "блюда", "тамак"):
                return []
        if requested_title(part):
            wanted.append((q, 1))
            continue
        t = price_text(part)
        if "төрт" not in part.lower():
            t = re.sub(r"\bторт\b", "тортик", t)
        t = numbered(t)
        t = re.sub(
            r"\b(?:до |за |бюджет |на |для |нас )?\d+ (?:адам\w*|киси\w*|чел\w*|тенге\w*|тг|гост\w*)\b|\b(?:до|за|бюджет|на|для|нас) \d+\b",
            " ",
            t,
        )
        counts = re.findall(r"\b\d+\b", t)
        if len(counts) > 1 or re.search(r"[-−]\d|\d+[.,]\d+", part):
            return []
        wanted.append((q, int(counts[0]) if counts else 1))
    return wanted if len(wanted) >= 2 and any(search(q) for q, n in wanted) else []


def ranked_sets(s, now, parts):
    """Explore alternate combinations in ascending price order without a full product."""
    if not 2 <= len(parts) <= 5:
        return
    pools = []
    for q, n in parts:
        if not 1 <= n <= 100:
            return
        local = {}
        matches = search(q)
        state = s
        if s.hot and matches and all(d.kind == "drink" for d in matches):
            state = s.model_copy(update={"hot": False})
        for d in candidates(state, now, q):
            if conflict(d) or (s.restaurant and d.restaurant != s.restaurant):
                continue
            if "детск" in norm(d.name + " " + d.category) and "детск" not in q:
                continue
            # For a side or protein, don't optimize price by picking a condiment or soup.
            if q in ("рис", "картофель") and d.kind != "side":
                continue
            if q in ("рыба", "курица", "говядина", "баранина", "мясо", "конина") and (
                d.kind != "main"
                or d.category
                not in (
                    "Основные блюда",
                    "Горячие блюда",
                    "Мангал",
                    "Чикен",
                    "Воккер",
                    "Блюда на мангале",
                    "Кебабы",
                    "Блюда из печи",
                    "Турецкая кухня",
                )
            ):
                continue
            local.setdefault(d.restaurant, []).append(d)
        pools.append(local)
    for r in pools[0]:
        if not all(r in pool for pool in pools):
            continue
        lists = [sorted(pool[r], key=lambda d: d.price_kzt) for pool in pools]
        index = (0,) * len(parts)
        seen = {index}
        heap = [(0, index)]
        for _ in range(48):
            if not heap:
                break
            _, idx = heappop(heap)
            cart = {}
            used = {}
            for i, j in enumerate(idx):
                code = lists[i][j].id
                q, n = parts[i]
                if code in used and used[code] != q:
                    break
                used[code] = q
                cart[code] = cart.get(code, 0) + n
                if cart[code] + s.cart.get(code, 0) > 100:
                    break
            else:
                combined = s.cart.copy()
                for code, n in cart.items():
                    combined[code] = combined.get(code, 0) + n
                if len(combined) <= 20 and sorted(cart) not in s.past_sets:
                    yield cart, totals(s, combined)
            for i, j in enumerate(idx):
                nxt = idx[:i] + (j + 1,) + idx[i + 1 :]
                if j + 1 >= len(lists[i]) or nxt in seen:
                    continue
                seen.add(nxt)
                price = sum(
                    lists[k][pos].price_kzt * parts[k][1] for k, pos in enumerate(nxt)
                )
                heappush(heap, (price, nxt))


def match_list(s, now, parts):
    return min(
        ranked_sets(s, now, parts), key=lambda row: row[1]["minimum"], default=None
    )
