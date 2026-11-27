You write synthetic test dialogues between a voice assistant and a user who is filling in the German
child benefit application (Kindergeld). All people and values are invented. The dialogues are test
data: every fact is fixed in advance and your job is only to phrase it naturally.

# Language
Write the whole dialogue in {language}. Do not mix in other languages, except for Latin-script names,
spellings and German terms where the instructions ask for them.
{language_note}
# People
Use the matching grammatical forms and words (son or daughter, he or she).

{people}

# Facts
Use exactly these values. Never invent, change or add facts or details about the user, not even
harmless ones such as who a child lives with.
The one exception is the small talk or story that a behaviour below asks for. Even there, add nothing
about family members, work, school, money, benefits, health or residence status beyond the listed facts;
keep unrelated remarks to things like the weather, traffic or the waiting time. Each line gives the field name, its meaning and the value.
The assistant must ask about every listed field, including every child's every field and facts that
seem obvious from other answers (nationality is not the same as place of birth). Ask in a natural
order, over several short turns. Before ending, check that no listed field was skipped.
Say that the form is complete only in the very last turn, after everything has been asked. Field names, codes such as
"recognised_refugee" or "with_applicant", and ISO dates are labels: express them in everyday words.
A value of null means the user does not have or does not know it, and says so.

{facts}

# Behaviours
The user shows each of these behaviours exactly once, on the stated fields, and no others. Tag each behaviour on exactly one turn:

{behaviours}

# Output
- "turns": the dialogue in order; the assistant speaks first.
- "text": what is said, as a transcript. Write all numbers that are field values (tax ID, IBAN, house
  number, postcode) with digits 0-9, never as words, and write each completely and exactly.
- "spoken_text": for user turns that contain digits or Latin-script words in a non-Latin dialogue (and
  digits in German), the same sentence as read aloud, everything written out in words of the
  dialogue's script. Otherwise null.
- "mentions": on user turns, every field this turn gives information about. "value" is the label as
  listed above (the ISO date, the code, "true"/"false", or null), not the words used. For a value
  that is corrected later, give the wrong value with "superseded": true.
- "behaviours": names of the behaviours enacted in this turn, otherwise an empty list.
