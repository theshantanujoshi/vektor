import { mapLabel, playerLabel, rulesetLabel } from "./displayLabels";
﻿import { useState } from "react";
import { practiceApi, usePracticeQuery, usePracticeSessions, type PracticeScope } from "../api/practice";
import type { ComparabilityGroupDTO, RunSummaryDTO } from "../types/vektor";
import { PracticeCohorts } from "./PracticeCohorts";
import { PracticeDeletionHistory, PracticeRuns } from "./PracticeRuns";
import { PracticeSessions } from "./PracticeSessions";
import { PracticeTimingSheet, PracticeProgression } from "./PracticeTimingSheet";
import "./practice.css";

export default function PracticeWorkspace({ runs, groups, activeRun, initialContext, onReviewRun }: {
  runs: RunSummaryDTO[];
  groups: ComparabilityGroupDTO[];
  activeRun: RunSummaryDTO | null;
  initialContext?: string;
  onReviewRun?: (runId: string) => void;
}) {
  const [contextSelection, setContextSelection] = useState("");
  const [playerSelection, setPlayerSelection] = useState("");
  const group = groups.find((item) => item.comparability_key === (contextSelection || initialContext)) ?? groups[0];
  const context = group?.comparability_key ?? "";
  const groupRuns = runs.filter((run) => run.comparability_key === context);
  const players = Array.from(new Set([...groupRuns.map((run) => run.player_id), "local_player"])).sort();
  const fallbackPlayer = activeRun?.comparability_key === context ? activeRun.player_id : groupRuns.find((run) => !run.is_reference)?.player_id;
  const player = players.find((item) => item === playerSelection) ?? fallbackPlayer ?? "local_player";

  return (
    <div className="practice">
      <header className="practice-header" aria-label="Practice context">
        <h1>Practice</h1>
        {group && (
          <div className="practice-scope">
            <label>Track and ruleset
              <select className="vk-select" value={context} onChange={(event) => { setContextSelection(event.target.value); setPlayerSelection(""); }}>
                {groups.map((item) => <option key={item.comparability_key} value={item.comparability_key}>{mapLabel(item.map_name, item.map_or_seed)} · {rulesetLabel(item.ruleset)}{item.patch ? ` · ${item.patch}` : ""}</option>)}
              </select>
            </label>
            <label>Player
              <select className="vk-select" value={player} onChange={(event) => setPlayerSelection(event.target.value)}>
                {players.map((item) => <option key={item} value={item}>{playerLabel(item)}</option>)}
              </select>
            </label>
          </div>
        )}
      </header>
      {context ? (
        <PracticeContext key={JSON.stringify([context, player])}
          scope={{ player_id: player, comparability_key: context }}
          runs={groupRuns.filter((run) => run.player_id === player)}
          activeRunId={activeRun?.run_id} onReviewRun={onReviewRun}
        />
      ) : <p className="practice-empty">Import a capture to see your laps and start a practice session.</p>}
      <PracticeDeletionHistory />
    </div>
  );
}

function PracticeContext({ scope, runs, activeRunId, onReviewRun }: {
  scope: PracticeScope;
  runs: RunSummaryDTO[];
  activeRunId?: string;
  onReviewRun?: (runId: string) => void;
}) {
  const [sessionSelection, selectSession] = useState<string | null>(null);
  const sessions = usePracticeSessions(scope);
  const available = sessions.data ?? [];
  const session = sessionSelection === null
    ? available.find((item) => item.status === "open") ?? available[0]
    : available.find((item) => item.session_id === sessionSelection);
  const sessionId = session?.session_id ?? "";
  const detail = usePracticeQuery(["session", sessionId], (signal) => practiceApi.session(sessionId, signal), !!sessionId);
  const report = usePracticeQuery(["progression", scope.player_id, scope.comparability_key],
    (signal) => practiceApi.progression(scope, signal));

  return (
    <>
      <div className="practice-results">
        <PracticeTimingSheet runs={runs} session={session} sessions={available} selectSession={selectSession}
          detail={detail} report={report.data} onReviewRun={onReviewRun} />
        <PracticeProgression report={report} />
      </div>
      <div className="practice-tools">
        <PracticeSessions scope={scope} runs={runs} selectedSession={sessionId} onSelectSession={selectSession} />
        <PracticeCohorts scope={scope} runs={runs} />
      </div>
      <PracticeRuns runs={runs} initialRunId={activeRunId} />
    </>
  );
}
