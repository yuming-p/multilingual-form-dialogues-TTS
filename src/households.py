"""Seeded generator for consistent synthetic households (ground truth)."""
import argparse
import random
from datetime import date, timedelta

from src.common import (ROOT, load_streets, load_yaml, test_iban, test_tax_id,
                        write_jsonl)

RECOGNISED = ("asylum_entitled", "recognised_refugee", "subsidiary_protection")
ABROAD = {"AF": ["AF", "PK", "IR"], "SY": ["SY", "TR", "LB"], "IQ": ["IQ", "TR"],
          "stateless": ["SY", "LB"]}


def _date_between(rng, start, end):
    return start + timedelta(days=rng.randrange((end - start).days + 1))


def _years_before(day, years):
    return date(day.year - years, day.month, min(day.day, 28))


def _age(born, ref):
    return ref.year - born.year - ((ref.month, ref.day) < (born.month, born.day))


def make_household(seed, language, index, spec, values, streets, nationalities):
    rng = random.Random(f"{seed}:{language}:{index}")
    ref = spec["reference_date"]
    nulls, variants = {}, {}

    def null(path, reason):
        nulls[path] = reason
        return None

    def pick(path, options):
        entry = rng.choice(options)
        if entry.get("variants"):
            variants[path] = rng.choice(entry["variants"])
        return entry["doc"]

    nationality = rng.choice(nationalities)
    origin = "SY" if nationality == "stateless" else nationality
    sex = rng.choice(["female", "male"])
    other_sex = "male" if sex == "female" else "female"
    names = values["given_names"][origin]

    born = _date_between(rng, date(1975, 1, 1), date(2003, 12, 31))
    if rng.random() < 0.2:  # hard case: 01.01. placeholder
        born = date(born.year, 1, 1)

    applicant = {"first_name": pick("applicant.first_name", names[sex])}
    if nationality == "AF" and rng.random() < 0.35:
        applicant["last_name"] = null("applicant.last_name", "does_not_exist")
    else:
        applicant["last_name"] = pick("applicant.last_name", values["family_names"][origin])
    applicant["birth_date"] = born.isoformat()
    applicant["place_of_birth"] = pick("applicant.place_of_birth", values["places_of_birth"][origin])
    applicant["nationality"] = nationality
    applicant["tax_id"] = (null("applicant.tax_id", rng.choice(["does_not_exist", "unknown_to_user"]))
                           if rng.random() < 0.2 else test_tax_id(rng))

    street = rng.choice(streets)
    applicant["address"] = {
        "street": street["street"],
        "house_number": str(rng.randint(1, 120)) + rng.choice(["", "", "", "a", "b"]),
        "postcode": rng.choice(values["postcodes"][street["city"]]),
        "city": street["city"],
        "care_of": (rng.choice(values["shelters"]) if rng.random() < 0.25
                    else null("applicant.address.care_of", "not_applicable")),
    }
    applicant["iban"] = (null("applicant.iban", "does_not_exist")
                         if rng.random() < 0.15 else test_iban(rng))

    marital = rng.choices(["married", "single", "separated", "divorced", "widowed"],
                          [50, 12, 13, 13, 12])[0]
    applicant["marital_status"] = marital
    status = rng.choice(spec["applicant"]["residence_status"]["values"])
    applicant["residence_status"] = status
    if status in RECOGNISED:
        earliest = max(date(2016, 1, 1), _years_before(born, -18))
        applicant["recognition_date"] = _date_between(rng, earliest, date(2026, 6, 30)).isoformat()
    else:
        applicant["recognition_date"] = null("applicant.recognition_date", "not_applicable")

    if marital == "widowed":
        residence = "deceased"
    elif marital == "married":
        residence = rng.choices(["same_household", "germany_elsewhere", "abroad", "unknown"],
                                [65, 5, 25, 5])[0]
    else:
        residence = rng.choices(["germany_elsewhere", "abroad", "unknown"], [35, 45, 20])[0]
    other = {"residence": residence}
    if residence == "unknown" and rng.random() < 0.4:
        other["name"] = null("other_parent.name", "unknown_to_user")
    else:
        other["name"] = pick("other_parent.name", names[other_sex])
    if residence in ("same_household", "germany_elsewhere"):
        other["country"] = "DE"
    elif residence == "abroad":
        other["country"] = rng.choice(ABROAD[nationality])
    else:
        other["country"] = null("other_parent.country",
                                "unknown_to_user" if residence == "unknown" else "not_applicable")

    # Children: under 25, and born when the applicant was at least 18.
    first_possible = max(_years_before(born, -18), _years_before(ref, 24))
    last_possible = min(_years_before(born, -45), ref - timedelta(days=30))
    count = rng.choices([1, 2, 3, 4, 5], [25, 30, 25, 12, 8])[0]
    births = sorted(_date_between(rng, first_possible, last_possible) for _ in range(count))
    child_names = []
    child_sexes = []
    children = []
    for i, child_born in enumerate(births):
        path = f"children.{i}"
        child_sex = rng.choice(["female", "male"])
        child_sexes.append(child_sex)
        unused = [n for n in names[child_sex]
                  if n["doc"] not in child_names + [applicant["first_name"], other["name"]]]
        child = {"first_name": pick(f"{path}.first_name", unused)}
        child_names.append(child["first_name"])
        child["birth_date"] = child_born.isoformat()
        child["tax_id"] = (null(f"{path}.tax_id", "unknown_to_user")
                           if rng.random() < 0.2 else test_tax_id(rng))
        child["residence"] = rng.choices(
            ["with_applicant", "with_relatives_germany", "abroad"], [80, 8, 12])[0]
        child["in_education"] = (rng.random() < 0.7 if _age(child_born, ref) >= 18
                                 else null(f"{path}.in_education", "not_applicable"))
        children.append(child)

    receives = rng.random() < 0.1
    benefits = {"receives": receives,
                "country": rng.choice(ABROAD[nationality]) if receives
                else null("benefits_abroad.country", "not_applicable")}

    return {"household_id": f"{language}-{index:04d}", "language": language,
            "meta": {"applicant_sex": sex, "other_parent_sex": other_sex,
                     "children_sex": child_sexes, "seed": seed},
            "data": {"applicant": applicant, "other_parent": other,
                     "children": children, "benefits_abroad": benefits},
            "nulls": nulls, "variants": variants}


def generate(seed, per_language=None):
    per_language = per_language or load_yaml("config/behaviours.yaml")["sampling"]["dialogues_per_language"]
    spec = load_yaml("config/field_spec.yaml")
    values = load_yaml("data/values.yaml")
    streets = load_streets()
    languages = load_yaml("config/languages.yaml")["languages"]
    return [make_household(seed, code, i, spec, values, streets, cfg["nationalities"])
            for code, cfg in languages.items() for i in range(per_language)]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--per-language", type=int)
    parser.add_argument("--out", default=ROOT / "outputs/households.jsonl")
    args = parser.parse_args()
    rows = generate(args.seed, args.per_language)
    write_jsonl(args.out, rows)
    print(f"{len(rows)} households -> {args.out}")
