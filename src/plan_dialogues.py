"""Fix behaviours, target fields and exact values for every dialogue before any LLM call."""
import argparse
import random
from collections import Counter
from datetime import date, timedelta

from src.common import (ROOT, load_streets, load_yaml, spec_for, test_iban, test_tax_id,
                        to_solar_hijri, write_jsonl)
from src.households import generate


def flatten(node, prefix=""):
    if isinstance(node, dict):
        items = node.items()
    elif isinstance(node, list):
        items = enumerate(node)
    else:
        yield prefix, node
        return
    for key, child in items:
        yield from flatten(child, f"{prefix}.{key}" if prefix else str(key))


def allowed(behaviour, language):
    return (language in behaviour.get("languages", [language])
            and language not in behaviour.get("not_languages", []))


def targets(behaviour, household, spec):
    """All field groups of this household that the behaviour could act on."""
    facts = dict(flatten(household["data"]))
    need = behaviour["requires"]
    if need == "several_values":
        count = len(household["data"]["children"])
        group = [f"children.{i}.{k}" for i in range(count) for k in ("first_name", "birth_date")]
        return [group] if count >= 2 else []
    found = []
    for path, value in facts.items():
        field = spec_for(spec, path)
        if field["category"] not in behaviour["applies_to"]:
            continue
        if need == "missing":
            ok = household["nulls"].get(path) in ("does_not_exist", "unknown_to_user")
        elif need == "spelling_variant":
            ok = bool(field.get("spelling_variants")) and path in household["variants"]
        elif need == "date":
            ok = field.get("format") == "date" and value is not None
        else:
            ok = value is not None
        if ok:
            found.append([path])
    return found


def wrong_value(rng, path, value, household, spec, values):
    """A plausible but different value, for the correction behaviour."""
    field = spec_for(spec, path)
    key = path.split(".")[-1]
    if field["metric"] == "boolean":
        return not value
    if field["metric"] == "category":
        return rng.choice([v for v in field["values"] if v != value])
    if field.get("format") == "date":
        shift = rng.choice([-365, -31, -1, 1, 31, 365])
        wrong = date.fromisoformat(value) + timedelta(days=shift)
        if wrong >= spec["reference_date"]:
            wrong = date.fromisoformat(value) - timedelta(days=abs(shift))
        return wrong.isoformat()
    if key == "iban":
        return test_iban(rng)
    if key == "tax_id":
        return test_tax_id(rng)
    if key == "postcode":
        pool = [p for codes in values["postcodes"].values() for p in codes]
    elif key == "house_number":
        pool = [str(n) for n in range(1, 121)]
    elif key == "city":
        pool = list(values["postcodes"])
    elif key == "care_of":
        pool = values["shelters"]
    else:
        origin = household["data"]["applicant"]["nationality"]
        origin = "SY" if origin == "stateless" else origin
        if key == "last_name":
            entries = values["family_names"][origin]
        elif key == "place_of_birth":
            entries = values["places_of_birth"][origin]
        elif key == "street":
            entries = [{"doc": s["street"]} for s in load_streets()]
        else:
            entries = sum(values["given_names"][origin].values(), [])
        pool = [e["doc"] for e in entries]
    return rng.choice([v for v in pool if v != value])


def build_behaviour(rng, name, group, household, spec, values):
    facts = dict(flatten(household["data"]))
    item = {"behaviour": name, "fields": group, "right": [facts[p] for p in group]}
    path = group[0]
    if name == "correction":
        item["wrong"] = wrong_value(rng, path, facts[path], household, spec, values)
    elif name == "spelling_variant":
        item["spoken"] = household["variants"][path]
    elif name == "calendar_conversion":
        item["solar_hijri"] = to_solar_hijri(facts[path])
    return item


def plan_language(rng, households, catalogue, spec, values):
    behaviours = catalogue["behaviours"]
    low, high = catalogue["sampling"]["behaviours_per_dialogue"]
    minimum = catalogue["sampling"]["min_examples_per_behaviour_per_language"]
    language = households[0]["language"]
    names = [n for n, b in behaviours.items() if allowed(b, language)]
    options = [{n: targets(behaviours[n], h, spec) for n in names} for h in households]
    chosen = [{} for _ in households]

    def free(i, name):
        used = {p for group in chosen[i].values() for p in group}
        return [g for g in options[i][name] if not used & set(g)]

    def can_take(i, name):
        return len(chosen[i]) < high and name not in chosen[i] and free(i, name)

    # Stratified part: rarest behaviour first, into the emptiest dialogues.
    for name in sorted(names, key=lambda n: sum(bool(o[n]) for o in options)):
        for _ in range(minimum):
            candidates = [i for i in range(len(households)) if can_take(i, name)]
            if not candidates:
                raise ValueError(f"{language}: cannot place {name} {minimum} times; "
                                 "use more households")
            fewest = min(len(chosen[i]) for i in candidates)
            i = rng.choice([i for i in candidates if len(chosen[i]) == fewest])
            chosen[i][name] = rng.choice(free(i, name))
    # Random part: fill each dialogue up to its sampled size.
    for i in range(len(households)):
        size = rng.randint(low, high)
        while len(chosen[i]) < size:
            candidates = [n for n in names if can_take(i, n)]
            if not candidates:
                break
            name = rng.choice(candidates)
            chosen[i][name] = rng.choice(free(i, name))
        if len(chosen[i]) < low:
            raise ValueError(f"{households[i]['household_id']}: fewer than {low} behaviours")

    plans = []
    for household, picked in zip(households, chosen):
        facts = []
        for path, value in flatten(household["data"]):
            fact = {"field": path, "label": value}
            if value is None:
                fact["null_reason"] = household["nulls"][path]
            elif spec_for(spec, path).get("latin_script") and language != "de":
                fact["latin_via"] = rng.choice(["spelled", "read_from_document"])
            facts.append(fact)
        plans.append({
            "dialogue_id": f"d-{household['household_id']}",
            "household_id": household["household_id"], "language": language, "facts": facts,
            "sexes": {k: household["meta"][k] for k in
                      ("applicant_sex", "other_parent_sex", "children_sex")},
            "behaviours": [build_behaviour(rng, n, g, household, spec, values)
                           for n, g in picked.items()]})
    return plans


def make_plans(seed, per_language=None):
    spec = load_yaml("config/field_spec.yaml")
    values = load_yaml("data/values.yaml")
    catalogue = load_yaml("config/behaviours.yaml")
    households = generate(seed, per_language)
    plans = []
    for language in load_yaml("config/languages.yaml")["languages"]:
        group = [h for h in households if h["language"] == language]
        plans += plan_language(random.Random(f"{seed}:plan:{language}"), group,
                               catalogue, spec, values)
    return households, plans


def pilot(plans, size=2):
    """Per language, greedily pick the dialogues that add the most new behaviours."""
    picked = []
    for language in dict.fromkeys(p["language"] for p in plans):
        rest = [p for p in plans if p["language"] == language]
        seen = set()
        for _ in range(size):
            best = max(rest, key=lambda p: len({b["behaviour"] for b in p["behaviours"]} - seen))
            rest.remove(best)
            seen |= {b["behaviour"] for b in best["behaviours"]}
            picked.append(best)
    return picked


def coverage(plans):
    return Counter((p["language"], b["behaviour"]) for p in plans for b in p["behaviours"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--per-language", type=int)
    args = parser.parse_args()
    households, plans = make_plans(args.seed, args.per_language)
    write_jsonl(ROOT / "outputs/households.jsonl", households)
    write_jsonl(ROOT / "outputs/dialogue_plans.jsonl", plans)
    write_jsonl(ROOT / "outputs/pilot_plans.jsonl", pilot(plans))
    table = coverage(plans)
    languages = list(dict.fromkeys(p["language"] for p in plans))
    print(f"{'behaviour':22}" + "".join(f"{c:>5}" for c in languages))
    for name in load_yaml("config/behaviours.yaml")["behaviours"]:
        print(f"{name:22}" + "".join(f"{table[(c, name)] or '-':>5}" for c in languages))
    print(f"{len(households)} households, {len(plans)} dialogue plans -> outputs/")
