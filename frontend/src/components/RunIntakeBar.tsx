import { useRef, useState } from "react";
import { ArrowDownRight, Flag, Plus, Upload } from "lucide-react";
import { ApiClientError } from "../api/client";
import { useIngestMutation, useSeedSyntheticMutation } from "../api/queries";
import { segmentLabel } from "./segmentLabel";
import { mapLabel, playerLabel, referenceLabel, rulesetLabel } from "./displayLabels";
import type { RunProjectionDTO, RunSummaryDTO } from "../types/vektor";
import { RunReferenceAction } from "./RunReferenceAction";

interface RunIntakeBarProps {
  activeRun: RunSummaryDTO | null;
  projection?: RunProjectionDTO;
  onReviewSegment: (id: string) => void;
  stepM: number;
  onChangeStepM: (step: number) => void;
  onSelectRun: (runId: string) => void;
  onError: (msg: string | null) => void;
}

export function RunIntakeBar({
  activeRun,
  projection,
  onReviewSegment,
  stepM,
  onChangeStepM,
  onSelectRun,
  onError,
}: RunIntakeBarProps) {
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [playerId, setPlayerId] = useState("local_player");
  const [isReference, setIsReference] = useState(false);
  const [mapUid, setMapUid] = useState("");
  const [ruleset, setRuleset] = useState("");

  const ingestMut = useIngestMutation();
  const seedMut = useSeedSyntheticMutation();

  const handleUpload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedFile) return;
    onError(null);
    try {
      const created = await ingestMut.mutateAsync({
        file: selectedFile,
        playerId,
        isReference,
        mapUid,
        ruleset,
      });
      setSelectedFile(null);
      if (fileInputRef.current) fileInputRef.current.value = "";
      setUploadOpen(false);
      onSelectRun(created.run_id);
    } catch (err) {
      onError(err instanceof ApiClientError ? `${err.code}: ${err.message}` : String(err));
    }
  };

  const handleSeedSuite = async () => {
    onError(null);
    try {
      const res = await seedMut.mutateAsync({ scenario: "baseline_suite" });
      const playerRuns = res.created_runs.filter((r) => !r.is_reference);
      const target = playerRuns[playerRuns.length - 1] ?? res.created_runs[0];
      if (target) onSelectRun(target.run_id);
    } catch (err) {
      onError(err instanceof ApiClientError ? `${err.code}: ${err.message}` : String(err));
    }
  };

  const handleSeedExtra = async (scenario: "ref_alt_line" | "route_divergence") => {
    onError(null);
    try {
      const res = await seedMut.mutateAsync({ scenario });
      if (res.created_runs[0]) onSelectRun(res.created_runs[0].run_id);
    } catch (err) {
      onError(err instanceof ApiClientError ? `${err.code}: ${err.message}` : String(err));
    }
  };

  const line = projection?.track?.valid_lines.find((candidate) => candidate.line_id === projection.aligned?.matched_line_id);
  const finding = projection?.attributions.find((item) => item.rank === 1);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const sampleAction = (
    <button type="button" disabled={seedMut.isPending} onClick={handleSeedSuite} className="vk-btn vk-btn-secondary">
      {seedMut.isPending ? "Loading samples…" : "Try sample runs"}
    </button>
  );

  return (
    <section aria-label="Lap result and capture import" className="lap-sheet">
      <div className="sheet-heading">
        <h1>{activeRun ? (activeRun.is_reference ? "Reference lap" : "Lap review") : "Your first lap"}</h1>
        <div className="sheet-actions">
        {activeRun && <RunReferenceAction key={activeRun.run_id} run={activeRun} />}
        <button type="button" aria-expanded={uploadOpen} aria-controls="telemetry-upload-drawer"
          onClick={() => setUploadOpen(!uploadOpen)} className="vk-btn vk-btn-secondary">
          <Plus size={15} aria-hidden="true" /> Import a capture
        </button>
        </div>
      </div>
      {activeRun ? (
        <>
          <div className="result-strip">
            <div className="result-time">
              <span>{activeRun.completed ? "Finish time" : "Elapsed · unfinished"}</span>
              <strong>{(activeRun.total_time_ms / 1000).toFixed(3)}<small> s</small></strong>
            </div>
            <div className="result-context">
              <strong>{mapLabel(activeRun.map_name, activeRun.map_or_seed)}</strong>
              <span>{playerLabel(activeRun.player_id)} · {rulesetLabel(activeRun.ruleset)}</span>
              <span>Compared with {line ? referenceLabel(line.line_id) + " · " + (line.total_time_ms / 1000).toFixed(3) + " s" : projection?.aligned ? referenceLabel(projection.aligned.matched_line_id) : projection ? "no matched reference" : "—"}</span>
            </div>
            {finding && <button type="button" className="segment-jump" onClick={() => onReviewSegment(finding.segment_id)}>
              <span>Review segment <ArrowDownRight size={16} aria-hidden="true" /></span>
              <strong>{segmentLabel(finding.segment_id)}</strong>
              <span>{Math.round(finding.deficit_ms_median)} ms estimated loss</span>
            </button>}
          </div>
          <div className="sheet-settings">
            <button type="button" aria-expanded={detailsOpen} onClick={() => setDetailsOpen(!detailsOpen)} className="sheet-details">
              {detailsOpen ? "Hide capture details" : "Capture details"}
            </button>
            <label>Trace resolution <select id="spatial-resolution" value={stepM} onChange={(event) => onChangeStepM(Number(event.target.value))}>
              <option value={1}>1 m</option><option value={2}>2 m</option><option value={5}>5 m</option>
            </select></label>
          </div>
          {detailsOpen && <dl className="capture-details">
            <div><dt>Run ID</dt><dd>{activeRun.run_id}</dd></div>
            <div><dt>Map UID</dt><dd>{activeRun.map_or_seed}</dd></div>
            <div><dt>Samples</dt><dd>{activeRun.observation_count.toLocaleString()}</dd></div>
          </dl>}
        </>
      ) : (
        <div className="first-lap">
          <Flag size={32} aria-hidden="true" />
          <h2>Open your first capture</h2>
          <p>Import a Trackmania capture to see your finish time and racing line, or explore sample laps.</p>
          {sampleAction}
        </div>
      )}
      {uploadOpen && (
        <form
          id="telemetry-upload-drawer"
          onSubmit={handleUpload}
          className="vk-card grid grid-cols-1 gap-3.5 p-4 sm:grid-cols-2 lg:grid-cols-6"
        >
          <div className="sm:col-span-2">
            <label htmlFor="telemetry-file" className="vk-label">
              Telemetry file
            </label>
            <input
              id="telemetry-file"
              ref={fileInputRef}
              type="file"
              accept=".jsonl,.ndjson,.csv,.json"
              onChange={(e) => setSelectedFile(e.target.files?.[0] ?? null)}
              className="mt-1.5 block w-full rounded-[var(--radius-control)] border border-[var(--border-strong)] bg-[var(--bg-well)] px-2.5 py-1.5 text-[11px] text-[var(--text-secondary)] file:mr-2.5 file:rounded-md file:border-0 file:bg-[var(--text-primary)] file:px-2.5 file:py-1 file:text-[11px] file:font-medium file:text-white hover:file:bg-[#1f2937]"
            />
            <p className="mt-1 text-[10px] text-[var(--text-muted)]">
              .jsonl · .ndjson · .csv · .json
            </p>
          </div>

          <div>
            <label htmlFor="intake-player-id" className="vk-label">
              Player ID
            </label>
            <input
              id="intake-player-id"
              value={playerId}
              onChange={(e) => setPlayerId(e.target.value)}
              placeholder="local_player"
              className="vk-input mt-1.5"
            />
          </div>

          <div>
            <label htmlFor="intake-map-uid" className="vk-label">
              Map UID override
            </label>
            <input
              id="intake-map-uid"
              value={mapUid}
              onChange={(e) => setMapUid(e.target.value)}
              placeholder="Optional"
              className="vk-input mt-1.5"
            />
          </div>

          <div>
            <label htmlFor="intake-ruleset" className="vk-label">
              Ruleset override
            </label>
            <input
              id="intake-ruleset"
              value={ruleset}
              onChange={(e) => setRuleset(e.target.value)}
              placeholder="Optional"
              className="vk-input mt-1.5"
            />
          </div>

          <div className="flex flex-col justify-between gap-2">
            <label className="mt-1 flex min-h-[28px] cursor-pointer items-center gap-2 text-[11px] font-medium text-[var(--text-secondary)]">
              <input
                type="checkbox"
                checked={isReference}
                onChange={(e) => setIsReference(e.target.checked)}
                className="vk-checkbox"
              />
              Mark as reference
            </label>
            <button
              type="submit"
              disabled={!selectedFile || ingestMut.isPending}
              className="vk-btn vk-btn-primary w-full"
            >
              <Upload strokeWidth={1.8} className="h-3.5 w-3.5" aria-hidden="true" />
              {ingestMut.isPending ? "Ingesting…" : "Ingest telemetry"}
            </button>
          </div>
        </form>
      )}
      {uploadOpen && activeRun && (
        <div className="sample-actions">
          {sampleAction}
          <button type="button" disabled={seedMut.isPending} className="vk-btn vk-btn-ghost" onClick={() => handleSeedExtra("ref_alt_line")}>Sample alternative line</button>
          <button type="button" disabled={seedMut.isPending} className="vk-btn vk-btn-ghost" onClick={() => handleSeedExtra("route_divergence")}>Sample corridor exit</button>
        </div>
      )}
    </section>
  );
}
