import copy
import json

import pytest

from src.common import ROOT, load_yaml
from src.generate import BudgetExceeded, Ledger, append_history, build_request, call, digest
from src.plan_dialogues import make_plans, pilot
from src.validate import as_label, partial_spellings, validate, warnings

PLANS = make_plans(2026)[1]
CFG = load_yaml("config/generation.yaml")


def request_for(plan):
    template = (ROOT / "prompts/dialogue_prompt.md").read_text(encoding="utf-8")
    return build_request(plan, CFG, template, load_yaml("config/behaviours.yaml"),
                         load_yaml("config/languages.yaml")["languages"])


def fake_dialogue(plan):
    """A minimal dialogue that satisfies a German plan."""
    words, mentions = [], []
    for fact in plan["facts"]:
        label = as_label(fact["label"])
        if label is not None:
            words.append(label)
        mentions.append({"field": fact["field"], "value": label, "superseded": False})
    for b in plan["behaviours"]:
        if b["behaviour"] == "correction":
            mentions.insert(0, {"field": b["fields"][0], "value": as_label(b["wrong"]),
                                "superseded": True})
        if b["behaviour"] == "spelling_variant":
            words.append(b["spoken"])
    turn = {"speaker": "user", "text": " ; ".join(words), "spoken_text": None,
            "mentions": mentions, "behaviours": [b["behaviour"] for b in plan["behaviours"]]}
    hello = {"speaker": "assistant", "text": "Hallo", "spoken_text": None,
             "mentions": [], "behaviours": []}
    return {"turns": [hello, turn]}


def test_validator_accepts_good_and_rejects_broken():
    for plan in (p for p in PLANS if p["language"] == "de"):
        good = fake_dialogue(plan)
        assert validate(good, plan) == []
        wrong = copy.deepcopy(good)
        wrong["turns"][1]["mentions"][-1]["value"] = "XX"
        assert validate(wrong, plan)
        untagged = copy.deepcopy(good)
        untagged["turns"][1]["behaviours"] = []
        assert validate(untagged, plan)


def test_requests_use_configured_model_and_hide_not_applicable():
    for plan in pilot(PLANS):
        request = request_for(plan)
        assert request["model"] == CFG["models"][plan["language"]]
        prompt = request["messages"][0]["content"]
        assert "{" not in prompt.split("# Facts")[1].split("# Output")[0]
        for fact in plan["facts"]:
            if fact.get("null_reason") == "not_applicable":
                assert f"- {fact['field']} (" not in prompt


def test_budget_stops_before_the_call(tmp_path):
    ledger = Ledger(tmp_path / "ledger.jsonl", budget=1.0)
    ledger.add(0.99)
    request = request_for(next(p for p in PLANS if p["language"] == "ps"))
    with pytest.raises(BudgetExceeded):
        call(None, CFG, request, ledger, tmp_path / "raw", 0)   # no client is ever touched
    assert Ledger(tmp_path / "ledger.jsonl", 1.0).spent == pytest.approx(0.99)


def test_history_appends_new_results_only(tmp_path):
    path = tmp_path / "history.jsonl"
    first = {"response_key": "a", "problems": []}
    for row in (first, first, {"response_key": "b", "problems": ["x"]}):
        append_history(path, row)
    assert [json.loads(line)["response_key"] for line in path.read_text().splitlines()] == ["a", "b"]


def test_validator_checks_spelling_and_repeated_tags():
    plan = next(p for p in PLANS if p["language"] == "de")
    good = fake_dialogue(plan)
    name = next(f["label"] for f in plan["facts"] if f["field"] == "applicant.first_name")

    def with_text(extra):
        changed = copy.deepcopy(good)
        changed["turns"][1]["text"] += " ; " + extra
        return validate(changed, plan)

    assert with_text("-".join(name.upper())) == []
    assert with_text("-".join(name.upper()[:3]) + "... nein") == []
    assert with_text("-".join(name.upper()[:-1]))
    assert warnings(good) == []
    good["turns"].append(copy.deepcopy(good["turns"][1]))
    assert warnings(good)


def test_spelling_in_parts():
    plan = {"facts": [{"field": "x", "label": "Greifswalder Straße"}, {"field": "y", "label": "Al Ahmad"}],
            "behaviours": []}
    check = lambda text: partial_spellings([{"text": text}], plan)
    assert check("A-L ثم A-H-M-A-D") == []
    assert check("G-R-E-I-F-S-W-A-L-D-E-R، وبعدين S-T-R-A-S-S-E") == []
    assert check("G-R-E-I-F-S-W-A-L-D-E-R")
    assert check("A-H-M-A-D")


def test_prompt_is_logged_for_cached_responses(tmp_path):
    request = request_for(PLANS[0])
    key = digest([request, 0])
    (tmp_path / "raw").mkdir()
    (tmp_path / "raw" / f"{key}.json").write_text("{}")
    call(None, CFG, request, Ledger(tmp_path / "ledger.jsonl", 1.0), tmp_path / "raw", 0)
    saved = json.loads((tmp_path / "requests" / f"{key}.json").read_text(encoding="utf-8"))
    assert saved["request"] == request
