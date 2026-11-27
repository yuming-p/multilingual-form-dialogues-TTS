# multilingual-form-dialogues-TTS

Reproducible synthetic household data, labelled form-filling dialogues and synthetic speech
for testing multilingual form assistants — German, Arabic and Pashto.

> Status: work in progress (demo, November 2026)
>
> Done: specs, value lists, household generator, dialogue planner, prompt, generation script,
> validator, tests, full run of 60 dialogues (all pass the automatic checks), speech prototype for
> one dialogue per language.
> Open: human and native-speaker review (text and audio), hard-case series, audio quality checks,
> speech for the remaining dialogues.

## Why

Voice-based assistants that help refugees fill in German official forms need to be tested
before they meet real users — without using real people's personal data. This repository
builds a small, fully synthetic test set for that purpose: every value is known in advance,
so any system that reads the dialogues or listens to the audio can be scored exactly,
even in languages the evaluator does not speak.

Example form: *Antrag auf Kindergeld* (KG1 + Anlage Kind), simplified.

## Pipeline

```
field spec + value lists ──► household generator ──► households.jsonl      (ground truth)
                                                           │
                         behaviour catalogue ──► planner ──► dialogue_plans.jsonl  (facts, behaviours)
                                                           │
                                                  LLM ──► validator ──► dialogues.jsonl (labelled turns)
                                                           │                    └► hard-case series
                                                   TTS ──► audio/ + quality checks
```

1. **Fields** — 25 fields from KG1 / Anlage Kind, labelled `identity`
   (stated values: names, dates, tax ID, IBAN, address) or `situational`
   (inferred values: marital status, residence status, where the other parent and the children live).
2. **Household generator** — draws consistent households from versioned value lists
   (names with spelling variants, places of birth, streets, residence statuses) with a fixed seed.
   Includes hard cases on purpose: missing family name, missing tax ID, Solar Hijri dates,
   01.01. placeholder birth dates, c/o shelter addresses.
3. **Dialogues** — an LLM writes conversations between a user and an assistant from the household
   data. The dialogue planner assigns each dialogue 2–4 real-world
   behaviours (correction of what they said before, uncertainty, story instead of answer, question back,
   calendar conversion, German terms inside the user's language, …), and each turn is
   labelled with the fields it mentions and the behaviour it enacts. 

   The demo has 20 dialogues per language. Behaviours are sampled stratified (≥ 5 examples per type and
   language where the type applies:
   calendar conversion only in Pashto, German terms not in German dialogues).
   For names and places in Arabic and Pashto dialogues, the user spells the Latin form or reads it
   from a document. A validator checks each dialogue against its plan; 
4. **Speech** — `notebooks/omnivoice_tts.ipynb` turns user turns in generated dialogue into voices for German, Arabic and Pashto with [OmniVoice](https://github.com/k2-fsa/OmniVoice) on a Colab GPU, one example per language. The OmniVoice weights are licensed CC-BY-NC (non-commercial). See
   [Speech prototype](#speech-prototype). You can listen to the generated voices under outputs/audio/.

German dialogues represent the same groups (from Syria, Afghanistan, Iraq) speaking German as a
second language. A further language is added through `config/languages.yaml`, its value lists and
any new nationalities or statuses.

## Quick start

```
pip install -r requirements.txt
python3 -m src.plan_dialogues     # households, dialogue plans
python3 -m src.generate --dry-run # cost bound, no API call
python3 -m src.generate           # pilot (paid; needs `ant auth login` or ANTHROPIC_API_KEY)
python3 -m src.generate --all     # all dialogues
python3 -m pytest
```

Models (`config/generation.yaml`): Claude Haiku 5.5 for German, Claude Sonnet 5.5 for Arabic and
Pashto. A budget of 3 USD is enforced over all runs. The validator checks labels, behaviour tags,
script, that names and numbers appear in the text and that spellings are complete.
Behaviours marked on several turns are listed as warnings. It cannot judge whether the wording supports a
situational label or a date, or whether the language is good; that needs human review.

## Generation time and output size

Full run of 27 November 2026, one request at a time, one attempt per dialogue. 20 dialogues per language.

| Language | Model | Average time per dialogue | Total time | Average output tokens |
|---|---|---|---|---|
| German | Claude Haiku 5.5 | about 17 s | about 5 min | about 3,800 |
| Arabic | Claude Sonnet 5.5 | about 25 s | about 8 min | about 4,400 |
| Pashto | Claude Sonnet 5.5 | about 35 s | about 10 min | about 4,700 |

Times are estimated from the intervals between saved responses and are approximate: reused responses
mean that some totals cover fewer than 20 calls (19 German, 20 Arabic, 17 Pashto intervals).

## Speech prototype

OmniVoice 0.2.1, seed 2026, user turns only.

| Language | Dialogue | Folder in `outputs/audio/` | Clips | Total audio |
|---|---|---|---|---|
| German | `d-de-0001` | `dialogue-german-0001` | 16 | about 49 s |
| Arabic (generated as Standard Arabic) | `d-ar-0009` | `dialogue-arabic-0009` | 22 | about 71 s |
| Pashto | `d-ps-0006` | `dialogue-pashto-0006` | 22 | about 82 s |

`outputs/audio/manifest.jsonl` links each clip to its text and labels.

**3 of the 22 Arabic clips are empty** (`turn_009`, `turn_023`, `turn_031` in `dialogue-arabic-0009`,
all very short answers), so 19 contain audio. They are marked `"failed": true` in the manifest. The
cause is not known, and the notebook does not yet detect or retry empty output.

What is known about quality:

- The German voice sounds Austrian on listening. The likely, untested cause is the automatically
  generated reference voice, which all turns of a dialogue clone.
- In 5 German and 1 Arabic clip, more than 60 % of the samples are near silent; these need listening.
- Arabic and Pashto audio has not been checked by a speaker.
- The three dialogues were chosen because their spoken text has no digits or Latin letters, so the
  audio does not show how those are read. The model-written `spoken_text` is not validated and is
  missing on some turns of other dialogues.
- Still planned: round-trip transcription, duration and silence checks, noise / phone-codec
  augmentation.

## Scoring

Ground truth is always the value as on the German documents. Identity fields are scored by
exact match after a fixed technical cleanup (whitespace, Unicode NFC, digit forms; Arabic letter forms
for Arabic only);
situational fields by category. See `config/field_spec.yaml`.

## Repository structure

```
config/field_spec.yaml      fields, categories, scoring
config/behaviours.yaml      conversation behaviours and sampling rules
config/languages.yaml       dialogue languages and household nationalities
prompts/dialogue_prompt.md  dialogue generation prompt
data/                       value lists (streets, postcodes, names, places)
src/                        generator, planner, dialogue generation, validator
notebooks/                  speech synthesis (Colab)
tests/                      consistency and reproducibility tests
outputs/                    households, plans, dialogues, audio
```

## Reproducibility

- Households and dialogue plans are deterministic: same seed, code and value lists give the same output.
- Every LLM request (prompt and settings) is saved in `outputs/llm/requests/`, the raw response under
  the same name in `outputs/llm/raw/`. Saved responses allow revalidation without new API calls. 
- Dataset versions are kept with git: code, prompts, configuration and outputs are committed together.

## Limitations

- Arabic and Pashto dialogues are generated, not written by native speakers; they need native review.
- Name and place lists are small and hand-compiled; sampling rates are assumptions, not statistics.
- Tax IDs use the test range (leading 0) and IBANs a non-existent bank code.
- Street/postcode combinations are not real addresses. Street names were compiled by hand.
- One simplified form only; eligibility rules are not modelled.

## Next steps

- Derived labels (eligibility, need for *Anlage Ausland*, follow-up needed).
- More forms and the remaining languages (Farsi, Dari, Turkish, Russian, Ukrainian, English).
- ASR benchmark on real vs. synthetic speech, and per-language-group evaluation.
- Reduce cost and improve speed: use the Batch API or shorter output (`spoken_text` produced in code)
  to cut cost, and send requests in parallel (with the budget stop counting calls in progress) to cut
  run time.
