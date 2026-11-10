/**
 * The applicant's review of the requirement ledger (`screen: "requirements"`).
 *
 * Identification returns a source-backed ledger, not a short ranking: `committed` and `choices` are
 * empty and every candidate lives in `requirements`. This module turns that ledger into a bounded,
 * fixed set of applicability questions shown together on one optional card. It never decides
 * applicability, a departure, or compliance, and it never hides a candidate from the ledger: the
 * rest stay in the code library.
 */
import type { IdentifyResult, RequirementRecord } from "../api/types.gen";
import { articleOf } from "../provisions";

/** How many rules the one "Rules that may apply" card shows. The rest stay in the code library. */
export const RULES_SHOWN = 6;

/** Applicability in the applicant's words: does this rule govern the proposed project? */
export type RequirementAnswer = "applies" | "does-not-apply" | "not-sure";

export interface RequirementQueue {
  /**
   * The rules on the card, at most `RULES_SHOWN`, in the engine's rank order. Chosen from the whole
   * ledger whether answered or not, so answering a row never pulls another one in.
   */
  shown: RequirementRecord[];
  /** Shown rules still waiting for an applicant answer. Unanswered means unanswered, never No. */
  waiting: number;
  /** Every Division B requirement in the project's Part (see `inScope`) the ledger discovered. */
  found: number;
}

const decided = (record: RequirementRecord) => Boolean(record.confirmed_at) || record.human_confirmed;

/** A rule can be asked about only when its source is verified and it has a real Division B article. */
const listable = (record: RequirementRecord) => record.division === "B" && record.source_status === "verified" && Boolean(record.provision_id);

/**
 * The building Part the project's own facts point to, from the engine's Part 9 entry check (Division A
 * 1.3.3.3.(1)): 9 when the confirmed height and area are within Part 9's limits, 3 when either is over
 * them, null while either is unknown. Occupancy stays with the applicant; this only narrows what is asked.
 */
export function projectPart(result: IdentifyResult | null | undefined): 3 | 9 | null {
  const nine = result?.scope_assessments?.find((assessment) => assessment.part === 9);
  if (!nine) return null;
  const size = nine.conditions.filter((condition) => condition.field === "storeys" || condition.field === "building_area_m2");
  if (nine.status === "boundary_not_met" || size.some((condition) => condition.status === "not_met")) return 3;
  return size.length === 2 && size.every((condition) => condition.status === "met") ? 9 : null;
}

/** A row found by more than a word match: named in the description, chosen by a person, kept from before, or picked by the ranker. */
const STRONG = new Set<RequirementRecord["discoveries"][number]["kind"]>(["explicit", "human", "previous", "model_search"]);
const strong = (record: RequirementRecord) => record.discoveries.some((discovery) => STRONG.has(discovery.kind));

/**
 * Whether a ledger row belongs in the questions for this project. A Part 9 house is not asked about
 * Part 3, 4, 6 or 7 rules (water slides, chlorine rooms, seismic isolation) on a word match alone, and
 * a Part 3 building is not asked about Part 9. A strong match always stays.
 */
export function inScope(record: RequirementRecord, part: 3 | 9 | null): boolean {
  if (part === null) return true;
  if (Number(record.provision_id?.split(".")[0]) === part) return true;
  return strong(record);
}

/** Uses other than a home, named in a rule's title ("Home-Type Care Occupancies", "Repair Garages"). */
const NOT_A_HOME = /\b(?:care|treatment|detention|assembly|mercantile|industrial|business|hotels?|hospitals?|schools?|farm|camps?|storage\s+garages?|repair\s+garages?|warehouses?|offices?)\b/i;

/** A word-match row whose title names another occupancy than the project's home use. */
function otherOccupancy(record: RequirementRecord, occupancy: string | null | undefined): boolean {
  return (occupancy === "single_family" || occupancy === "multi_family") && NOT_A_HOME.test(record.title);
}

export interface QueueOptions {
  /** The project's occupancy (`occupancy` fact), to leave out rules for other uses. */
  occupancy?: string | null;
  /** Articles another card already asks about (a coded rule), so they are not asked twice. */
  covered?: ReadonlySet<string>;
}

/**
 * The fixed set of rules for the one card. Ledger rows are already ordered by the engine's rank: strong
 * finds are chosen first, then word matches inside the project's Part that are not about another
 * occupancy; the chosen rows keep the engine's order. Never decides applicability.
 */
export function requirementQueue(result: IdentifyResult | null | undefined, opts: QueueOptions = {}, limit: number = RULES_SHOWN): RequirementQueue {
  const part = projectPart(result);
  const rows = (result?.requirements ?? []).filter((record) => listable(record) && inScope(record, part));
  const open = rows.filter((record) => !opts.covered?.has(articleOf(record.provision_id ?? ""))
    && (strong(record) || !otherOccupancy(record, opts.occupancy)));
  const picked = new Set([...open.filter(strong), ...open.filter((record) => !strong(record))].slice(0, limit));
  const shown = open.filter((record) => picked.has(record));
  return { shown, waiting: shown.filter((record) => !decided(record)).length, found: rows.length };
}

/** The stored answer on a ledger row, or null while it still waits for the applicant. */
export function requirementAnswer(record: RequirementRecord): RequirementAnswer | null {
  if (!decided(record)) return null;
  if (record.disposition === "exclude") return "does-not-apply";
  if (record.disposition === "include") return "applies";
  return "not-sure";
}

/** A condition the ledger could not resolve keeps the rule conditional, never silently applicable. */
function roleOf(record: RequirementRecord): "supporting" | "conditional" {
  return record.conditions.some((condition) => condition.status !== "provided") ? "conditional" : "supporting";
}

/** The acknowledgement stored for "it applies": the decision itself, not a technical finding. */
export const APPLIES_REASON = "The applicant confirmed this rule applies to this project.";

/** What is stored when the applicant answers without a reason: the answer itself, and that no reason was given. */
export const NO_REASON: Record<Exclude<RequirementAnswer, "applies">, string> = {
  "does-not-apply": "The applicant said this rule does not apply to this project. No reason given.",
  "not-sure": "The applicant is not sure whether this rule applies to this project. No reason given.",
};

export interface RequirementDecision {
  disposition: "include" | "exclude" | "review";
  role: "varied" | "supporting" | "admin" | "conditional" | "unresolved";
  reason: string;
}

/**
 * The request for one answer. Applicability and departure stay separate: "applies" records the
 * scope decision only, and the departure is asked afterwards on its own card.
 */
export function requirementDecision(record: RequirementRecord, answer: RequirementAnswer, reason = ""): RequirementDecision {
  if (answer === "applies") return { disposition: "include", role: roleOf(record), reason: APPLIES_REASON };
  // The engine stores a reason with every decision. A reason is optional for the applicant, so the
  // stored one says plainly that none was given rather than inventing one.
  const typed = reason.trim() || NO_REASON[answer];
  return answer === "does-not-apply"
    ? { disposition: "exclude", role: "unresolved", reason: typed }
    : { disposition: "review", role: "unresolved", reason: typed };
}

/** The plain name for a rule card: its article title, or the article number when the title is empty. */
export function requirementTopic(record: RequirementRecord): string {
  return record.title.trim() || record.provision_id || record.id;
}

/** How the decision reads back on the card and in the ledger. */
export const ANSWER_LABEL: Record<RequirementAnswer, string> = {
  applies: "Applies",
  "does-not-apply": "Doesn’t apply",
  "not-sure": "Not sure",
};
