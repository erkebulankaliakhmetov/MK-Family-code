"""Read-only comparison of the supplied XLSX with the source JSON and CSV."""

import json
import re
import zipfile
from collections import Counter
from xml.etree import ElementTree as ET

from app.config import ROOT
from app.ingredients import conflict, hints
from app.menu import ALL, MENU, RAW, REPORT


def sheet(z, n):
    strings = []
    if "xl/sharedStrings.xml" in z.namelist():
        strings = [
            "".join(i.itertext()) for i in ET.fromstring(z.read("xl/sharedStrings.xml"))
        ]
    xml = ET.fromstring(z.read(f"xl/worksheets/sheet{n}.xml"))
    columns = {}
    for number, row in enumerate(xml.findall(".//{*}row")):
        data = {}
        for c in row.findall("{*}c"):
            key = re.sub("[0-9]", "", c.attrib["r"])
            value = "".join(c.itertext())
            data[key] = strings[int(value)] if c.attrib.get("t") == "s" else value
        if number == 0:
            columns = data
        else:
            yield {name: data.get(key, "") for key, name in columns.items()}


def run():
    with zipfile.ZipFile(ROOT / "data/MK_Family_menu_database.xlsx") as z:
        menu, restaurants, delivery, notes = [list(sheet(z, i)) for i in range(1, 5)]
    errors = []

    def compare(title, actual, expected):
        if len(actual) != len(expected):
            errors.append(title + " row count")
        for n, (a, b) in enumerate(zip(actual, expected), 2):
            for key in set(a) | set(b):
                v = b.get(key)
                val = (
                    ""
                    if v is None
                    else "да"
                    if v is True
                    else ", ".join(v)
                    if isinstance(v, list)
                    else str(v)
                )
                if a.get(key) != val:
                    errors.append(f"{title} {n}/{key}: {a.get(key)!r} != {val!r}")

    compare("menu", menu, RAW["menu"])
    branches = [
        {**{k: r[k] for k in ("name", "cuisine", "hours_source", "positions")}, **b}
        for r in RAW["restaurants"]
        for b in r["branches"]
    ]
    compare("restaurants", restaurants, branches)
    compare(
        "delivery",
        delivery,
        [dict(parameter=k, value=v) for k, v in RAW["delivery"].items()],
    )
    compare("notes", notes, [dict(note=n) for n in RAW["notes"]])
    old = ROOT / "archive/2026-12-26/MK_Family_menu_database.json"
    original = (
        {r["id"]: r for r in json.loads(old.read_text("utf8"))["menu"]}
        if old.exists()
        else {}
    )
    changes = [
        k
        for k, d in ALL.items()
        if original
        and (
            k not in original
            or any(
                original[k][f] != getattr(d, f)
                for f in ("price_kzt", "restaurant", "name")
            )
        )
    ]
    return {
        **REPORT,
        "xlsx_rows": len(menu),
        "xlsx_errors": errors,
        "vs_26_dec_changed_prices_names_restaurants": changes,
        "spiciness": Counter(d.spiciness for d in ALL.values()),
        "pepper_on_side_or_in_combo": sum(
            "острым пер" in d.spiciness_note for d in ALL.values()
        ),
        "description": sum(bool(d.description) for d in ALL.values()),
        "review_required": [d.id for d in ALL.values() if conflict(d)],
        "protein_source_count": sum(bool(d.main_protein_auto) for d in ALL.values()),
        "protein_hints_count": sum(bool(hints(d)) for d in ALL.values()),
        "not_orderable": sorted(set(ALL) - set(MENU)),
    }


if __name__ == "__main__":
    result = run()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["xlsx_errors"]:
        raise SystemExit(1)
