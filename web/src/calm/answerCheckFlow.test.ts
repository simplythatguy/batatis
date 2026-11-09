import assert from "node:assert/strict";
import test from "node:test";
import { componentHarness, nodes, text } from "../../scripts/component-harness.mjs";
import { emptyCase } from "../intake.ts";
import { planFactAnswer, planInput } from "../intakeView.ts";
import { getGaps, reducer } from "../model.ts";
import type { Action } from "../model.ts";
import type { Case } from "../types.ts";
import * as deck from "./deck.ts";
import * as journey from "./journey.ts";
import * as calendarDate from "./calendarDate.ts";

const QUESTION = { id: "oq_quals", text: "What are your qualifications?", why: "Section D names who is responsible.", field: "qualifications.answer" };

/** The deck opened on one typed question; `checks` records what is sent to the engine's answer check. */
async function mounted(verdict: (answer: string) => { ok: boolean; reason: string }) {
  let c: Case = { ...emptyCase("owner"), description: "A two storey house.", questions: [QUESTION] };
  let session = { queue: [] as string[], index: 0, seen: [] as string[], packages: {}, ruleUnsure: [], authorityUnsure: false };
  const updateSession = (patch) => { session = { ...session, ...(typeof patch === "function" ? patch(session) : patch) }; };
  const dispatch = (action: Action) => { c = reducer(c, action); };
  const checks: { field: string; answer: string; question?: string }[] = [];
  const typed = { value: "", choices: {} as Record<string, string> };
  const h = await componentHarness(new URL("./QuestionDeck.tsx", import.meta.url), "CaseDeck", {
    "../store": { useCase: () => ({ c, dispatch, gaps: getGaps(c), engineId: "case-test", sectionCLookup: { source: "live" }, reading: { intake: "done", identify: "done", busy: null }, drafting: null, requestCheck() {} }) },
    "../api/client": { engine: { checkAnswer: async (_id: string, body: { field: string; answer: string; question?: string }) => { checks.push(body); return { ...verdict(body.answer), source: "rule" }; } } },
    "../screens/CodeCheck": { useCandidateAnswer: () => ({ onAnswer() {}, onDeparture: async () => null, decisionNoteFor: () => "" }) },
    "./deck": deck,
    "./departure": await import("./departure.ts"),
    "./journey": journey,
    "./calendarDate": calendarDate,
    "../intakeView": { NOT_SURE: "Not sure", planFactAnswer, planInput },
    "../model": await import("../model.ts"),
    "../intakeFields": await import("../intakeFields.ts"),
    "../provisions": await import("../provisions.ts"),
    "./session": { getSession: () => session, useSession: () => session, updateSession },
    "./begin": { useCurrentApplication: () => ({ app: { status: "draft" }, locked: false, readOnly: false }) },
    "./useDeckExtras": { useDeckExtras: () => ({ options: {}, extras: { failed: {}, checklists: null } }) },
    "./account": { useAccount: () => ({ user: { id: "test", role: "applicant" } }) },
    "./useQuestionDraft": { useQuestionDraft: () => ({ value: typed.value, setValue: (v) => { typed.value = typeof v === "function" ? v(typed.value) : v; }, choices: typed.choices, setChoices: (v) => { typed.choices = typeof v === "function" ? v(typed.choices) : v; }, conflict: null, confirmValue() {} }) },
    "./assistant/assistant": { setAssistantContext() {} },
    "./assistant/questionContext": { questionContext: () => ({}) },
    "./applications": { readOnlyStatus: () => ({}) },
    "../api/sync": { engineGeneration: () => 1 },
    "./icons": { Icon24: "icon" },
  }, { location: { hash: "#/questions", replace() {} }, window: {}, document: { addEventListener() {}, removeEventListener() {} } });
  const focus = `q-${QUESTION.id}`;
  const render = async () => { await h.render({ focus, codeFirst: false }); await new Promise((r) => setTimeout(r, 0)); return h.render({ focus, codeFirst: false }); };
  const ok = (tree) => nodes(tree, (n) => n.type?.name === "OkRow")[0];
  const alerts = (tree) => nodes(tree, (n) => n.type === "p" && n.props?.role === "alert").map(text);
  return { h, render, ok, alerts, checks, typed, answer: () => c.questions.find((q) => q.id === QUESTION.id)?.answer };
}

test("experience typed as a qualification is refused with its reason, kept as the draft, and not saved", async () => {
  const reason = "That’s experience, not a qualification. Name a registration, like P.Eng. with APEGA, or say none yet.";
  const m = await mounted((answer) => (/P\.Eng/.test(answer) ? { ok: true, reason: "" } : { ok: false, reason }));
  m.typed.value = "I build 1000 homes a year";
  let tree = await m.render();
  m.ok(tree).props.onOk();
  tree = await m.render();
  tree = await m.render();
  assert.deepEqual({ ...m.checks[0] }, { field: `question.${QUESTION.id}`, answer: "I build 1000 homes a year", question: QUESTION.text });
  assert.ok(m.alerts(tree).some((line) => line.includes("experience, not a qualification")), "the reason is shown on the card");
  assert.equal(m.answer(), undefined, "a refused answer is not saved as the answer");
  assert.equal(m.typed.value, "I build 1000 homes a year", "the applicant's words stay as the draft");

  m.typed.value = "P.Eng., APEGA member #12345";
  tree = await m.render();
  m.ok(tree).props.onOk();
  await m.render();
  await m.render();
  assert.equal(m.answer(), "P.Eng., APEGA member #12345", "a credential is checked once and saved");
  m.h.unmount();
});
