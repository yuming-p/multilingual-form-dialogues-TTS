"""Shared loading, identifiers, calendar conversion and value cleanup."""
import csv
import json
import unicodedata
from datetime import date
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "0123456789" * 2)


def load_yaml(name):
    return yaml.safe_load((ROOT / name).read_text(encoding="utf-8"))


def load_streets():
    with open(ROOT / "data/streets.csv", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def write_jsonl(path, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def spec_for(spec, path):
    """Field definition for a path such as 'children.0.birth_date'."""
    node = spec
    for part in path.split("."):
        if not part.isdigit():
            node = node[part]
    return node


def normalise(value, field=None, language=None):
    if not isinstance(value, str):
        return value
    value = unicodedata.normalize("NFC", value).translate(DIGITS).strip()
    if language == "ar":
        value = value.translate(str.maketrans("یک", "يك"))
    if field in ("iban", "tax_id"):
        value = "".join(value.split())
    return value


def tax_check_digit(first_ten):
    """ISO 7064 MOD 11,10, as used by the Steuer-ID."""
    product = 10
    for d in first_ten:
        total = (int(d) + product) % 10 or 10
        product = (total * 2) % 11
    return str((11 - product) % 10)


def test_tax_id(rng):
    """Leading 0 marks the test range; real Steuer-IDs never start with 0."""
    body = "0" + "".join(str(rng.randrange(10)) for _ in range(9))
    return body + tax_check_digit(body)


def test_iban(rng):
    """Checksum-valid German IBAN with the non-existent bank code 00000000."""
    bban = "00000000" + f"{rng.randrange(10**10):010d}"
    check = 98 - int(bban + "131400") % 97  # "DE00" -> 13 14 00
    return f"DE{check:02d}{bban}"


def to_solar_hijri(iso):
    """Gregorian ISO date -> Solar Hijri 'YYYY-MM-DD' (arithmetic 33-year cycle)."""
    g = date.fromisoformat(iso)
    before_month = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    gy2 = g.year + 1 if g.month > 2 else g.year
    days = (355666 + 365 * g.year + (gy2 + 3) // 4 - (gy2 + 99) // 100
            + (gy2 + 399) // 400 + g.day + before_month[g.month - 1])
    year = -1595 + 33 * (days // 12053)
    days %= 12053
    year += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        year += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        month, day = 1 + days // 31, 1 + days % 31
    else:
        month, day = 7 + (days - 186) // 30, 1 + (days - 186) % 30
    return f"{year:04d}-{month:02d}-{day:02d}"
