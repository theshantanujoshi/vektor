import { Flag } from "lucide-react";
import { practiceApi, usePracticeAction } from "../api/practice";
import type { RunSummaryDTO } from "../types/vektor";
import { PracticeActionStatus } from "./PracticeFeedback";

export function RunReferenceAction({ run }: { run: RunSummaryDTO }) {
  const action = usePracticeAction("runs");
  const unavailable = run.curation_status === "excluded" || run.curation_status === "deleting";
  return (
    <div className="run-reference-action">
      <button type="button" className="vk-btn vk-btn-secondary" disabled={action.isPending || unavailable}
        aria-pressed={run.is_reference}
        title={unavailable ? "Restore this run before changing its reference status." : "Reference laps provide comparison lines for this track and ruleset."}
        onClick={() => action.mutate(async () => {
          const result = await practiceApi.setReference(run.run_id, !run.is_reference);
          return result.is_reference ? "Reference set. Future comparisons can use this lap." : "Reference removed. This is a player lap again.";
        })}>
        <Flag size={15} aria-hidden="true" />
        {action.isPending ? "Saving reference…" : run.is_reference ? "Remove reference" : "Set as reference"}
      </button>
      <PracticeActionStatus action={action} />
    </div>
  );
}
