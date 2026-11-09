import { useState } from "react";
import type { RequirementRecord } from "../api/types.gen";
import { useCase } from "../store";
import { Icon24 } from "./icons";
import { ANSWER_LABEL, NO_REASON, requirementAnswer, requirementTopic, type RequirementAnswer } from "./requirements";
import { codeHref } from "./routes";

const ANSWERS: RequirementAnswer[] = ["applies", "does-not-apply", "not-sure"];

/** A reason the applicant typed, never the stored "no reason given" line. */
function typedReason(record: RequirementRecord): string {
  const stored = record.confirmation_reason?.trim() ?? "";
  return Object.values(NO_REASON).includes(stored) || requirementAnswer(record) === "applies" ? "" : stored;
}

/**
 * The rules on the "Rules that may apply" card, one row each: the rule's name and article, and one tap
 * for applies, doesn't apply or not sure. Each tap saves on its own; a reason is optional. A row left
 * alone stays unanswered. Applicability only: an "applies" becomes that rule's departure card.
 */
export function RuleRows({ rows }: { rows: RequirementRecord[] }) {
  const { decideRequirement } = useCase();
  const [picked, setPicked] = useState<Record<string, RequirementAnswer>>({});
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [reasons, setReasons] = useState<Record<string, string>>({});

  function send(record: RequirementRecord, answer: RequirementAnswer, reason = "") {
    const id = record.id;
    setPicked((p) => ({ ...p, [id]: answer }));
    setBusy((b) => ({ ...b, [id]: true }));
    setNotes((n) => ({ ...n, [id]: "" }));
    void decideRequirement(record, answer, reason).then((error) => {
      setBusy((b) => ({ ...b, [id]: false }));
      if (!error) return;
      // Nothing was saved: the row shows its stored answer again, with the reason.
      setPicked((p) => { const { [id]: _drop, ...rest } = p; return rest; });
      setNotes((n) => ({ ...n, [id]: error }));
    });
  }

  if (!rows.length) return null;
  return (
    <ul className="cf-rule-rows">
      {rows.map((record) => {
        const id = record.id;
        const topic = requirementTopic(record);
        const current = picked[id] ?? requirementAnswer(record);
        const askWhy = current === "does-not-apply" || current === "not-sure";
        const reason = reasons[id] ?? typedReason(record);
        const saveReason = () => {
          const typed = reason.trim();
          if (current && askWhy && typed && typed !== typedReason(record)) send(record, current, typed);
        };
        return (
          <li key={id} className="cf-rule-row">
            <span className="cf-rule-row-name">
              {topic}
              {record.provision_id && <a className="cf-rule-row-cite" href={codeHref(record.provision_id)} title="Show the code">{record.provision_id}</a>}
            </span>
            <span className="cf-rule-row-pick" role="group" aria-label={`Does ${topic} apply to your project?`}>
              {ANSWERS.map((answer) => (
                <button key={answer} type="button" className="cf-rule-row-opt" aria-pressed={current === answer} disabled={busy[id]}
                  onClick={() => current !== answer && send(record, answer)}>
                  {current === answer && <Icon24 name="check" size={14} stroke={2} />}
                  {ANSWER_LABEL[answer]}
                </button>
              ))}
            </span>
            {askWhy && (
              <input className="cf-uline cf-rule-row-why" aria-label={`Why, for ${topic} (optional)`} placeholder="Why? (optional)" value={reason}
                onChange={(e) => setReasons((r) => ({ ...r, [id]: e.target.value }))} onBlur={saveReason}
                onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); e.stopPropagation(); e.currentTarget.blur(); } }} />
            )}
            {notes[id] && <p className="cf-note cf-rule-row-note" role="alert"><span className="cf-dot is-warning" aria-hidden="true" />{notes[id]}</p>}
          </li>
        );
      })}
    </ul>
  );
}
