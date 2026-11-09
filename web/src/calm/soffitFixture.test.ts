/**
 * The 2026-11-09 live walk, as a deck: the infill house whose soffit edge is 0.20 m from the line.
 * The case starts from what the engine reads from the description (engine/tests/fixtures/
 * soffit_infill_edmonton.json, checked against the engine in test_intake_soffit_fixture.py) and the
 * ledger that walk's identification returned. The walk answers each card the way the applicant did and
 * lists every card from "Here's what I understood" to the case drafts.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import type { IdentifyResult, RequirementRecord } from "../api/types.gen.ts";
import { emptyCase } from "../intake.ts";
import { getGaps, reducer } from "../model.ts";
import type { RuleDef, RuleIndex } from "../rules/evaluate.ts";
import type { Case, Fact } from "../types.ts";
import { buildDeck, type DeckItem, type DeckOptions } from "./deck.ts";
import { journeyAnswerAction } from "./journey.ts";
import type { RuleData } from "./rulesView.ts";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "../../..");
const read = (path: string) => JSON.parse(readFileSync(join(ROOT, path), "utf8"));
const FIXTURE = read("engine/tests/fixtures/soffit_infill_edmonton.json") as {
  description: string;
  read: { field: string; value: Fact["value"]; quote: string }[];
  plan: { variance_needed: "likely" | "not_indicated" | "unknown"; questions: { field: string; text: string; priority: "critical" | "administrative"; kind: "missing" | "conflict" }[] };
  ledger: { provision_id: string; division: string; title: string }[];
};
const index: RuleIndex = read("engine/data/rules/index.json");
const DATA: RuleData = { index, rules: Object.fromEntries(index.rules.map((id) => [id, read(`engine/data/rules/${id}.json`) as RuleDef])) };

function readCase(): Case {
  const facts: Fact[] = FIXTURE.read.map((r, n) => ({
    id: `read-${n}`, field: r.field, value: r.value, kind: "pointed", status: "unconfirmed",
    source: { type: "user_text", ref: "intake:description", quote: r.quote },
  }));
  const text = FIXTURE.description;
  const questions = FIXTURE.plan.questions.map((q) => ({ id: `intake.${q.field}`, ...q, why: "", unblocks: [], splits: [], provision: null }));
  const pointers = facts.map((f) => {
    const start = text.indexOf(f.source.quote ?? "");
    return { fact_id: f.id, field: f.field, method: "rules", source_ref: "description", page: null, start, end: start + (f.source.quote ?? "").length, verified: true, quote: f.source.quote, project_context: true };
  });
  const c = reducer(emptyCase("homebuilder"), { type: "setDescription", text });
  return reducer(c, { type: "noteIntake", text, result: { case_id: "c", case_version: 1, facts, record: {
    ran_at: "2026-11-09", text_sha256: null, pointers, files: [], conflicts: [], unresolved_citations: [],
    model: { status: "off", model: null, reason: null, pointed: 0, proposed: 0, dropped: 0, input_tokens: 0, output_tokens: 0 },
    plan: { next: "questions", scope: { status: "in_scope", regime: null, message: null, cue: null, start: null, end: null, scores: {}, override_allowed: true },
      fork: { variance_needed: FIXTURE.plan.variance_needed, explanation: "", cues: [], halves: [] }, questions, asked: questions, not_sure: [],
      pre_application: { jurisdiction_id: null, jurisdiction_name: null, resolved_by: null, steps: [] }, route_notice: null, candidates_seen: 0 },
  } } as never });
}

const row = (r: FIXTURE_ROW): RequirementRecord => ({
  id: `NBC-AE:${r.division}:${r.provision_id}`, provision_id: r.provision_id, division: r.division as RequirementRecord["division"], title: r.title,
  role: "unresolved", disposition: "review", applicability: "unknown", human_confirmed: false, confirmation_fingerprint: null,
  confirmation_reason: null, confirmed_at: null, needs_review: true, source_status: "verified", citation: `NBC(AE) 2023 p2, Div ${r.division}, Article ${r.provision_id}`,
  quote: "", quote_provision_id: `${r.provision_id}(1)`, pdf_page: 1, pdf_page_end: null, source_sha256: "abc", discoveries: [],
  evidence: [], evidence_ids: [], conditions: [], review_reasons: [],
} as RequirementRecord);
type FIXTURE_ROW = (typeof FIXTURE.ledger)[number];

function identified(c: Case): Case {
  const result = {
    mode: "live", narrowed: false, committed: [], choices: [], decisions: {}, articles: [], questions: [], open_questions: [],
    requirements: FIXTURE.ledger.map(row), case_version: 2, message: "", label: "",
    scope_assessments: [{ part: 9, status: "not_determined", limitation: "", basis: [], conditions: [
      { field: "storeys", status: "met", values: [], fact_ids: [], explanation: "" },
      { field: "building_area_m2", status: "met", values: [], fact_ids: [], explanation: "" },
      { field: "occupancy", status: "unknown", values: [], fact_ids: [], explanation: "" },
    ] }],
    benchmark: { identified: false, basis: "none", provision: null, provision_id: null, citation: null, sentence: null, departure: null, departure_status: "none", question: null, objectives: [], functions: [], attribution_missing: false },
  } as unknown as IdentifyResult;
  return reducer(c, { type: "noteIdentify", result });
}

/** Every card the applicant meets from the reading to the drafts, answered the way the walk did. */
function walk(): string[] {
  let c = identified(readCase());
  const seen = new Set<string>();
  const opts = (): DeckOptions => ({ rules: DATA, seen, identify: "done", intake: "done", statements: "review", confirmAuthority: true });
  const met: string[] = [];
  for (let guard = 0; guard < 60; guard++) {
    const item: DeckItem | undefined = buildDeck(c, getGaps(c), opts()).find((i) => i.stage !== "paperwork");
    if (!item) break;
    met.push(`${item.kind}: ${item.title}${item.kind === "code-ledger" ? ` [${item.requirements?.map((r) => r.provision_id).join(" ")}]` : ""}`);
    if (item.kind === "drafts") break;
    if (item.kind === "understood") {
      c = reducer(c, { type: "confirmFacts", ids: item.ids ?? [] });
      c = reducer(c, journeyAnswerAction({ ...item, key: item.acknowledgementKey ?? item.key }, "acknowledged"));
    } else if (item.kind === "rule" && item.rule) {
      // "Add this rule to my application": the departure becomes a Code check card answered Yes.
      const id = item.rule.provision.id;
      // The same card `provisionCandidate` (screens/SectionC.tsx) makes from the engine's provision.
      c = reducer(c, { type: "addCandidate", candidate: {
        id: `search-${id}`, topic: item.rule.title, provision: id, part: 9, benchmark: false, identified: true, suggestion: "search",
        quote: { text: "", citation: item.rule.provision.citation, source: "code" },
        departure: "do something other than what this sentence requires", clarifyingQuestion: "Which part of this sentence does the design not follow?", answer: null,
      } });
      c = reducer(c, { type: "answerCandidate", id: `search-${id}`, answer: "yes" });
    } else if (item.kind === "departure") {
      const cand = c.candidates.find((a) => a.id === item.ref)!;
      c = { ...c, identify: { ...c.identify!, benchmark: { ...c.identify!.benchmark, provision: cand.provision, departure_status: "confirmed" } } } as Case;
    } else if (item.kind === "route") {
      c = reducer(c, journeyAnswerAction(item, "acknowledged"));
      c = reducer(c, { type: "setDetail", field: "journey.route", value: "variance", section: "B" } as never);
    } else if (item.kind === "plan" && item.plan) {
      // Not sure: kept open for the officer, never asked again.
      const record = c.intake!.record;
      c = reducer(c, { type: "noteIntakeRecord", record: { ...record, plan: { ...record.plan!, not_sure: [...record.plan!.not_sure, item.plan.id] } } });
    } else seen.add(item.key);
  }
  return met;
}

test("the soffit walk: one understood card, the coded rule, its departure, one optional rules card, then the drafts", () => {
  // Before this fix the same walk met a conflict question for the wall distance, the route card, a
  // "Does a roof soffit project?" card, and then one "Does this rule apply?" card per ledger row,
  // refilled after every answer (1,051 of them on the live ledger).
  assert.deepEqual(walk(), [
    "understood: Here’s what I understood",
    "rule: The code’s standard way allows no roof overhang above a wall this close to the property line.",
    "departure: How does your design differ?",
    "code-ledger: Rules that may apply [9.10.15.4. 9.10.15.3. 9.10.15.1. 9.10.14.5. 9.10.14.4. 9.10.12.4.]",
    "drafts: Your case",
  ]);
});

test("the understood card lists the wall distance and the soffit facts by name, none assumed", () => {
  const item = buildDeck(identified(readCase()), [], { rules: DATA, identify: "done", intake: "done" }).find((i) => i.kind === "understood")!;
  const rows = Object.fromEntries((item.rows ?? []).map((r) => [r.field, r]));
  assert.equal(rows.limiting_distance_m?.value, 0.3, "the wall's 0.30 m is on the card");
  assert.equal(rows.soffit_to_property_line_m?.value, 0.2);
  assert.equal(rows.soffit_projects?.value, true);
  assert.equal(rows.faces_public_way?.value, false);
  assert.equal(rows.building_area_m2?.value, 150);
  assert.ok((item.rows ?? []).every((r) => !r.assumed), "every row is read from the words");
  assert.ok(!(item.rows ?? []).some((r) => r.field.startsWith("statement.")), "no generic 'What we read' row for a named fact");
});
