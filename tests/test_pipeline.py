import random
from datetime import date

from src import common
from src.households import RECOGNISED, generate
from src.plan_dialogues import allowed, coverage, flatten, make_plans

SPEC = common.load_yaml("config/field_spec.yaml")
CATALOGUE = common.load_yaml("config/behaviours.yaml")


def test_same_seed_same_output():
    assert make_plans(7) == make_plans(7)
    assert make_plans(7) != make_plans(8)


def test_household_dependencies():
    for h in generate(1, 500):
        a, other = h["data"]["applicant"], h["data"]["other_parent"]
        born = date.fromisoformat(a["birth_date"])
        assert (a["recognition_date"] is not None) == (a["residence_status"] in RECOGNISED)
        assert (a["marital_status"] == "widowed") == (other["residence"] == "deceased")
        assert other["residence"] != "same_household" or a["marital_status"] == "married"
        assert 1 <= len(h["data"]["children"]) <= 5
        assert len(h["meta"]["children_sex"]) == len(h["data"]["children"])
        for child in h["data"]["children"]:
            child_born = date.fromisoformat(child["birth_date"])
            assert child_born < SPEC["reference_date"]
            assert (child_born - born).days >= 17 * 365
            age = (SPEC["reference_date"] - child_born).days / 365.25
            assert age < 25
            assert (child["in_education"] is None) or age >= 17.99
        for path, value in flatten(h["data"]):
            field = common.spec_for(SPEC, path)
            if value is None:
                assert field.get("nullable"), path
                assert h["nulls"][path] in SPEC["null_reasons"]
            elif field["metric"] == "category":
                assert value in field["values"], (path, value)


def test_identifiers():
    rng = random.Random(0)
    for _ in range(200):
        tax = common.test_tax_id(rng)
        assert len(tax) == 11 and tax[0] == "0" and tax[-1] == common.tax_check_digit(tax[:10])
        iban = common.test_iban(rng)
        assert len(iban) == 22 and iban[4:12] == "00000000"
        assert int(iban[4:] + "1314" + iban[2:4]) % 97 == 1


def test_solar_hijri_known_dates():
    assert common.to_solar_hijri("2024-03-20") == "1403-01-01"
    assert common.to_solar_hijri("2025-03-21") == "1404-01-01"
    assert common.to_solar_hijri("2025-03-20") == "1403-12-30"
    assert common.to_solar_hijri("1979-02-11") == "1357-11-22"


def test_normalise():
    assert common.normalise(" DE12 3456 ", "iban") == "DE123456"
    assert common.normalise("۱۲٣", "house_number") == "123"
    assert common.normalise("ی", language="ar") == "ي"
    assert common.normalise("ی", language="ps") == "ی"


def test_behaviour_restrictions_and_coverage():
    households, plans = make_plans(2026)
    sampling = CATALOGUE["sampling"]
    low, high = sampling["behaviours_per_dialogue"]
    assert len(plans) == 3 * sampling["dialogues_per_language"]
    by_id = {h["household_id"]: h for h in households}
    table = coverage(plans)
    for language in ("de", "ar", "ps"):
        for name, behaviour in CATALOGUE["behaviours"].items():
            if allowed(behaviour, language):
                assert table[(language, name)] >= sampling["min_examples_per_behaviour_per_language"], (language, name)
            else:
                assert table[(language, name)] == 0
    for plan in plans:
        assert low <= len(plan["behaviours"]) <= high
        used = [p for b in plan["behaviours"] for p in b["fields"]]
        assert len(used) == len(set(used))
        for b in plan["behaviours"]:
            path = b["fields"][0]
            field = common.spec_for(SPEC, path)
            if b["behaviour"] == "unknown_value":
                assert b["right"] == [None] and field["nullable"]
            else:
                assert None not in b["right"]
            if b["behaviour"] == "correction":
                assert b["wrong"] != b["right"][0]
            if b["behaviour"] == "calendar_conversion":
                assert field["format"] == "date"
            if b["behaviour"] == "spelling_variant":
                assert b["spoken"] == by_id[plan["household_id"]]["variants"][path] != b["right"][0]
