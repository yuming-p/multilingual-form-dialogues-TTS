"""Check one generated dialogue against its plan. Returns a list of problems (empty = passed)."""
import re
import unicodedata
from collections import Counter

from src.common import load_yaml, normalise, spec_for

DIGIT_FIELDS = ("tax_id", "iban", "house_number", "postcode")
PASHTO_LETTERS = set("ټډړږښڼېۍځڅ")
LETTER = r"[^\W\d_]"
# Letter-by-letter spellings such as "A-L A-H-M-A-D"
SPELLING = re.compile(rf"(?<![\w-]){LETTER}(?:-{LETTER}(?!\w))+(?:[\s,،–-]+{LETTER}(?:-{LETTER}(?!\w))+)*")


def as_label(value):
    if value is None:
        return None
    return str(value).lower() if isinstance(value, bool) else str(value)


def squash(text):
    """For finding values in text: normalised digits, no case, spaces or hyphens (spelled letters)."""
    return re.sub(r"[\s\-‐‑.,]", "", normalise(text)).casefold()


def letters_only(text):
    return "".join(c for c in squash(text) if c.isalnum())


def partial_spellings(users, plan):
    """Spelled-out letters that do not add up to a whole value. A value may be spelled in parts with
    words in between ("A-L then A-H-M-A-D"). Abandoned attempts ("F-A-T-...") pass."""
    values = [as_label(f["label"]) for f in plan["facts"] if f["label"] is not None]
    for b in plan["behaviours"]:
        values += [as_label(b.get("wrong")), b.get("spoken")]
    parts = [[letters_only(w) for w in re.split(r"[\s\-/]+", v)] for v in values if v]
    found = []
    for turn in users:
        runs = []
        for match in SPELLING.finditer(turn["text"]):
            abandoned = turn["text"][match.end():].lstrip().startswith(("...", "…", "-"))
            if len(letters_only(match.group())) >= 3 or runs:
                runs.append((match.group(), letters_only(match.group()), abandoned))
        # short runs such as "A-L" before the first long one count towards the whole
        everything = "".join(letters_only(m.group()) for m in SPELLING.finditer(turn["text"]))
        for text, spelled, abandoned in runs:
            complete = any(
                "".join(words[i:j]) == spelled
                and all(w in everything for w in words if len(w) > 1)
                for words in parts
                for i in range(len(words)) for j in range(i + 1, len(words) + 1))
            if len(spelled) >= 3 and not abandoned and not complete:
                found.append(f"incomplete or wrong spelling: {text}")
    return found


def warnings(dialogue):
    """Oddities for human review. They do not fail a dialogue or cause a paid retry."""
    count = Counter(name for t in dialogue.get("turns") or [] for name in set(t["behaviours"]))
    return [f"behaviour marked on {n} turns: {name}" for name, n in sorted(count.items()) if n > 1]


def validate(dialogue, plan, spec=None):
    spec = spec or load_yaml("config/field_spec.yaml")
    problems = []
    turns = dialogue.get("turns") or []
    if not turns or turns[0]["speaker"] != "assistant":
        return ["dialogue must start with the assistant"]
    language = plan["language"]
    users = [t for t in turns if t["speaker"] == "user"]
    said = squash(" ".join(t["text"] for t in users))
    labels = {f["field"]: as_label(f["label"]) for f in plan["facts"]}

    mentions = {}
    for turn in users:
        for m in turn["mentions"]:
            if m["field"] not in labels:
                problems.append(f"unknown field {m['field']}")
            mentions.setdefault(m["field"], []).append(m)

    for fact in plan["facts"]:
        path, label = fact["field"], labels[fact["field"]]
        final = [m["value"] for m in mentions.get(path, []) if not m["superseded"]]
        key = path.split(".")[-1]
        if label is None:
            if any(v not in (None, "null") for v in final):
                problems.append(f"{path}: value given although the label is null")
            continue
        if not final:
            problems.append(f"{path}: never stated")
            continue
        if normalise(final[-1], key) != normalise(label, key):
            problems.append(f"{path}: final value {final[-1]!r}, expected {label!r}")
        field = spec_for(spec, path)
        in_text = field.get("latin_script") or key in DIGIT_FIELDS
        if in_text and squash(label) not in said:
            problems.append(f"{path}: {label!r} does not appear in the user's words")

    problems += partial_spellings(users, plan)

    planned = {b["behaviour"]: b for b in plan["behaviours"]}
    tagged = {name for t in turns for name in t["behaviours"]}
    problems += [f"behaviour missing: {n}" for n in sorted(set(planned) - tagged)]
    problems += [f"behaviour not planned: {n}" for n in sorted(tagged - set(planned))]

    if "correction" in planned:
        b = planned["correction"]
        wrong = as_label(b["wrong"])
        if not any(m["superseded"] and m["value"] == wrong for m in mentions.get(b["fields"][0], [])):
            problems.append("correction: the wrong value is never given")
    if "spelling_variant" in planned:
        if squash(planned["spelling_variant"]["spoken"]) not in said:
            problems.append("spelling_variant: the variant spelling does not appear")
    if "calendar_conversion" in planned:
        b = planned["calendar_conversion"]
        if b["solar_hijri"][:4] not in said:
            problems.append("calendar_conversion: Solar Hijri year does not appear")
        if squash(b["right"][0]) in said:
            problems.append("calendar_conversion: the Gregorian date is said by the user")

    letters = [c for t in turns for c in t["text"] if c.isalpha()]
    arabic = sum("ARABIC" in unicodedata.name(c, "") for c in letters) / max(len(letters), 1)
    if language == "de" and arabic > 0.01:
        problems.append("German dialogue contains Arabic script")
    if language != "de" and arabic < 0.6:
        problems.append(f"only {arabic:.0%} of letters are in Arabic script")
    if language == "ps" and not PASHTO_LETTERS & set(letters):
        problems.append("no Pashto-specific letters: probably Dari or Farsi")
    if language == "ar" and PASHTO_LETTERS & set(letters):
        problems.append("Arabic dialogue contains Pashto letters")
    return problems
