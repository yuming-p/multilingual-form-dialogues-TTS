"""Generate dialogues from the plans with Claude, within a hard budget.

  python3 -m src.plan_dialogues          # first: writes the plans
  python3 -m src.generate --dry-run      # cost bound, no API call
  python3 -m src.generate                # pilot: 2 dialogues per language
  python3 -m src.generate --all          # all planned dialogues
"""
import argparse
import hashlib
import json
from datetime import datetime, timezone

from src.common import ROOT, load_yaml, spec_for, write_jsonl
from src.validate import as_label, validate, warnings

LANGUAGE_NOTES = {
    "de": "The user speaks German as a second language: simple sentences, small mistakes.\n",
    "ar": "Use everyday Levantine or Iraqi Arabic for the user, matching their nationality, and clear "
          "Standard Arabic for the assistant.\n",
    "ps": "Write Afghan Pashto in Pashto orthography. Do not use Dari or Farsi words or grammar.\n",
}
LATIN = {"spelled": "the user says it and spells it letter by letter in Latin letters (F-A-T-...)",
         "read_from_document": "the user reads it from a German document, written in Latin letters"}
FALLBACK_MODELS = ("claude-sonnet-5-5",)   # these retry some refusals server-side


class BudgetExceeded(Exception):
    pass


def response_schema(behaviour_names):
    def obj(properties):
        return {"type": "object", "properties": properties,
                "required": list(properties), "additionalProperties": False}

    text_or_null = {"anyOf": [{"type": "string"}, {"type": "null"}]}
    mention = obj({"field": {"type": "string"}, "value": text_or_null,
                   "superseded": {"type": "boolean"}})
    turn = obj({"speaker": {"type": "string", "enum": ["assistant", "user"]},
                "text": {"type": "string"}, "spoken_text": text_or_null,
                "mentions": {"type": "array", "items": mention},
                "behaviours": {"type": "array",
                               "items": {"type": "string", "enum": behaviour_names}}})
    return obj({"turns": {"type": "array", "items": turn}})


def build_prompt(plan, template, catalogue, language_name):
    spec = load_yaml("config/field_spec.yaml")
    facts = []
    for fact in plan["facts"]:
        if fact.get("null_reason") == "not_applicable":
            continue
        about = spec_for(spec, fact["field"])["description"]
        line = f"- {fact['field']} ({about}): {json.dumps(as_label(fact['label']), ensure_ascii=False)}"
        if fact["label"] is None:
            line += f" ({fact['null_reason'].replace('_', ' ')})"
        elif "latin_via" in fact:
            line += f"  [{LATIN[fact['latin_via']]}]"
        facts.append(line)
    sexes = plan["sexes"]
    people = [f"- applicant (the user): {sexes['applicant_sex']}",
              f"- other parent: {sexes['other_parent_sex']}"]
    people += [f"- children.{i}: {sex}" for i, sex in enumerate(sexes["children_sex"])]
    behaviours = []
    for item in plan["behaviours"]:
        values = {"field": ", ".join(item["fields"]), "right": as_label(item["right"][0]),
                  "wrong": as_label(item.get("wrong")), "spoken": item.get("spoken"),
                  "solar_hijri": item.get("solar_hijri")}
        text = catalogue["behaviours"][item["behaviour"]]["instruction"].format(**values).strip()
        behaviours.append(f"- {item['behaviour']} (fields: {values['field']}): {text}")
    return (template.replace("{language}", language_name)
            .replace("{language_note}", LANGUAGE_NOTES.get(plan["language"], ""))
            .replace("{people}", "\n".join(people))
            .replace("{facts}", "\n".join(facts))
            .replace("{behaviours}", "\n".join(behaviours)))


def build_request(plan, cfg, template, catalogue, languages):
    model = cfg["models"][plan["language"]]
    prompt = build_prompt(plan, template, catalogue, languages[plan["language"]]["name"])
    schema = response_schema(list(catalogue["behaviours"]))
    thinking = {"thinking": {"type": "disabled"}} if model in cfg["thinking_off"] else {}
    return {**thinking, "model": model, "max_tokens": cfg["max_tokens"],
            "messages": [{"role": "user", "content": prompt}],
            "output_config": {"effort": cfg["effort"],
                              "format": {"type": "json_schema", "schema": schema}}}


def cost(cfg, model, input_tokens, output_tokens):
    price = cfg["price_usd_per_million_tokens"][model]
    return (input_tokens * price["input"] + output_tokens * price["output"]) / 1e6


def worst_cost(cfg, request):
    """Upper bound: one input token per byte of request, and output up to max_tokens."""
    size = len(json.dumps(request, ensure_ascii=False).encode("utf-8"))
    return cost(cfg, request["model"], size, request["max_tokens"])


class Ledger:
    """Money spent, kept on disk so that the budget holds across runs."""

    def __init__(self, path, budget):
        self.path, self.budget = path, budget
        lines = path.read_text().splitlines() if path.exists() else []
        self.spent = sum(json.loads(line)["usd"] for line in lines)

    def check(self, worst):
        if self.spent + worst > self.budget:
            raise BudgetExceeded(f"spent ${self.spent:.3f}; the next call could cost ${worst:.3f}, "
                                 f"over the ${self.budget:.2f} budget")

    def add(self, usd, **info):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a") as f:
            f.write(json.dumps({"usd": usd, **info}) + "\n")
        self.spent += usd


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:20]


def append_history(path, row):
    """Keep every result. A cached rerun with the same outcome is not added again."""
    old = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    seen = {(r["response_key"], tuple(r["problems"])) for r in map(json.loads, old)}
    if (row["response_key"], tuple(row["problems"])) not in seen:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def api_extras(model):
    """Parameters sent besides the request itself."""
    if model in FALLBACK_MODELS:
        return {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
    return {}


def log_request(directory, key, request, attempt):
    """Save exactly what is sent (prompt and settings), under the same name as the response."""
    path = directory / f"{key}.json"
    if not path.exists():
        directory.mkdir(parents=True, exist_ok=True)
        record = {"attempt": attempt, "request": request, "extras": api_extras(request["model"])}
        path.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")


def call(client, cfg, request, ledger, cache_dir, attempt):
    """One API call, or the cached raw response of an identical earlier one."""
    key = digest([request, attempt])
    cached = cache_dir / f"{key}.json"
    if cached.exists():
        log_request(cache_dir.parent / "requests", key, request, attempt)
        return key, json.loads(cached.read_text(encoding="utf-8"))
    worst = worst_cost(cfg, request)
    ledger.check(worst)
    log_request(cache_dir.parent / "requests", key, request, attempt)
    extras = api_extras(request["model"])
    try:
        messages = client.beta.messages if extras else client.messages
        response = messages.create(**request, **extras)
    except Exception as error:
        # A request rejected with a 4xx is not billed; otherwise assume the worst.
        status = getattr(error, "status_code", None)
        if not (status and 400 <= status < 500):
            ledger.add(worst, key=key, error=type(error).__name__)
        raise
    raw = response.to_dict()
    usage = raw["usage"]
    inputs = sum(usage.get(k) or 0 for k in
                 ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
    # A fallback model is billed at the same or a lower price than the requested one.
    ledger.add(cost(cfg, request["model"], inputs, usage["output_tokens"]), key=key,
               model=raw["model"], input_tokens=inputs, output_tokens=usage["output_tokens"])
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    return key, raw


def generate_one(client, cfg, plan, request, ledger, cache_dir):
    for attempt in range(1 + cfg["max_retries_per_dialogue"]):
        key, raw = call(client, cfg, request, ledger, cache_dir, attempt)
        dialogue, stop = {"turns": []}, raw["stop_reason"]
        if stop == "end_turn":
            text = "".join(b["text"] for b in raw["content"] if b["type"] == "text")
            dialogue = json.loads(text)
            problems = validate(dialogue, plan)
        else:
            problems = [f"stop reason: {stop}"]
        if not problems or stop in ("refusal", "max_tokens"):   # a retry would not help
            break
    return {"dialogue_id": plan["dialogue_id"], "household_id": plan["household_id"],
            "language": plan["language"], "model": raw["model"], "response_key": key,
            "prompt_hash": digest(request),   # changes whenever prompt or settings change
            "generated_at": datetime.fromtimestamp(
                (cache_dir / f"{key}.json").stat().st_mtime, timezone.utc).isoformat(timespec="seconds"),
            "attempts": attempt + 1, "problems": problems, "warnings": warnings(dialogue), "turns": dialogue["turns"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--all", action="store_true", help="all plans instead of the pilot")
    parser.add_argument("--language", help="only this language; other results are kept")
    parser.add_argument("--retries", type=int, help="override max_retries_per_dialogue")
    parser.add_argument("--dry-run", action="store_true", help="show the cost bound only")
    args = parser.parse_args()

    cfg = load_yaml("config/generation.yaml")
    if args.retries is not None:
        cfg["max_retries_per_dialogue"] = args.retries
    catalogue = load_yaml("config/behaviours.yaml")
    languages = load_yaml("config/languages.yaml")["languages"]
    template = (ROOT / "prompts/dialogue_prompt.md").read_text(encoding="utf-8")
    source = ROOT / "outputs" / ("dialogue_plans.jsonl" if args.all else "pilot_plans.jsonl")
    plans = [json.loads(line) for line in source.read_text(encoding="utf-8").splitlines()]
    if args.language:
        plans = [p for p in plans if p["language"] == args.language]
        if not plans:
            parser.error(f"no plans for language {args.language!r}")
    requests = [build_request(p, cfg, template, catalogue, languages) for p in plans]
    ledger = Ledger(ROOT / "outputs/llm/ledger.jsonl", cfg["budget_usd"])

    if args.dry_run:
        bound = sum(worst_cost(cfg, r) for r in requests)
        print(f"{len(plans)} dialogues, one attempt each: at most ${bound:.2f}. "
              f"Spent so far ${ledger.spent:.2f} of ${ledger.budget:.2f}.")
        return

    import anthropic
    client = anthropic.Anthropic()
    out = ROOT / "outputs" / ("dialogues.jsonl" if args.all else "pilot_dialogues.jsonl")
    history = out.with_name("pilot_history.jsonl" if not args.all else "dialogues_history.jsonl")
    kept = []
    if args.language and out.exists():
        kept = [row for row in map(json.loads, out.read_text(encoding="utf-8").splitlines())
                if row["language"] != args.language]
    rows = []
    try:
        for plan, request in zip(plans, requests):
            row = generate_one(client, cfg, plan, request, ledger, ROOT / "outputs/llm/raw")
            rows.append(row)
            append_history(history, row)
            write_jsonl(out, rows + kept)
            status = "ok" if not row["problems"] else f"{len(row['problems'])} problems"
            print(f"{row['dialogue_id']}  {row['model']}  {status}  (total ${ledger.spent:.3f})")
    except BudgetExceeded as stop:
        print(f"Stopped: {stop}")
    passed = sum(not r["problems"] for r in rows)
    print(f"{passed}/{len(rows)} passed validation -> {out}")


if __name__ == "__main__":
    main()
