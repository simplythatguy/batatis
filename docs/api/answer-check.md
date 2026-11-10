# Answer check

A typed answer counts only when it answers its question. Code: `engine/answer_check.py`.

## Route

`POST /cases/{id}/answers/check` with `{ field, answer, question? }` returns `{ ok, reason, source }`.
It saves nothing. `source` is `rule`, `ai` (the judge read it) or `fallback` (AI off or failed, and no
rule could accept it). The question deck, the paperwork sheet and the professional screen call it on
Continue; a refusal keeps the words as the draft and shows `reason` under the card.

## Order

1. Rules, for every free-text field in `KINDS` (process statements, qualifications, registration
   numbers, names, addresses, legal descriptions, the departure, drafting and code questions).
   Empty, filler (`idk`, `asdf`, `test`, `yes` to an open question), keyboard mash, jokes, reassurance
   ("trust me") and contradictions with confirmed facts (storeys, sprinklers, a named professional) are refused.
2. Qualifications need a credential or registration (P.Eng., APEGA, AAA, Safety Codes Officer, ...),
   a role with its scope ("in-house designer, responsible for the window design"), or an honest none
   ("none yet, we will retain an engineer"). Volume, years and reputation are experience: refused.
3. The judge (Claude, `BATATIS_ANSWER_CHECK_MODEL`, default `claude-sonnet-5-5`, metered through
   `llm_gate`) reads only what rules cannot decide: statements that passed the rules, and unclear answers.
   With AI off, an unclear answer is refused (`fallback`).

## Server enforcement

- Completeness (`engine/completeness.py`) adds a blocking `answer:<field>` gap for a saved answer that
  rules refuse, or that the judge refused (cached verdict). The answer stays saved as the draft; the form
  stays locked until it is rewritten. Placeholders like `TBD` keep their existing missing-answer gap.
- `POST /cases/{id}/intake/answers` and `POST /cases/{id}/identify/benchmark` refuse a non-answer with 422
  and the reason.
- Judge verdicts are cached per server instance. An unclear statement is locked only where a verdict
  exists; an unclear qualification is always locked.
