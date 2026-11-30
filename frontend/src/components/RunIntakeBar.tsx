import { useRef, useState } from "react";
import { ChevronDown, ChevronUp, FlaskConical, GitBranch, Plus, Upload } from "lucide-react";
import { ApiClientError } from "../api/client";
import { useIngestMutation, useSeedSyntheticMutation } from "../api/queries";
import type { RunSummaryDTO } from "../types/vektor";

interface RunIntakeBarProps {
  activeRun: RunSummaryDTO | null;
  totalRuns: number;
  stepM: number;
  onChangeStepM: (step: number) => void;
  onSelectRun: (runId: string) => void;
  onError: (msg: string | null) => void;
}

export function RunIntakeBar({
  activeRun,
  totalRuns,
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

  const headline = activeRun
    ? activeRun.map_name ?? activeRun.map_or_seed
    : "Telemetry attribution workbench";

  return (
    <section aria-label="Run session header and ingestion controls" className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="vk-eyebrow">Run analysis</span>
            {activeRun && (
              <span
                className={`vk-chip ${
                  activeRun.is_reference ? "vk-chip-warning" : "vk-chip-neutral"
                }`}
              >
                {activeRun.is_reference ? "Reference" : "Player run"}
              </span>
            )}
            {activeRun?.has_attributions && (
              <span className="vk-chip vk-chip-success">
                <span className="h-1 w-1 rounded-full bg-[var(--success)]" aria-hidden="true" />
                Analyzed
              </span>
            )}
            {activeRun && !activeRun.completed && (
              <span className="vk-chip vk-chip-danger">DNF</span>
            )}
          </div>
          <h1 className="mt-1.5 text-[24px] font-semibold leading-[1.15] tracking-[-0.03em] text-[var(--text-primary)] sm:text-[27px]">
            {headline}
          </h1>
          <p className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11.5px] text-[var(--text-secondary)]">
            {activeRun ? (
              <>
                <span className="font-mono text-[11px] font-medium text-[var(--text-primary)]">
                  {activeRun.run_id}
                </span>
                <span className="text-[var(--text-faint)]">·</span>
                <span>{activeRun.is_reference ? "Matched reference line" : `Player ${activeRun.player_id}`}</span>
                <span className="text-[var(--text-faint)]">·</span>
                <span className="font-mono tabular-nums">
                  {activeRun.observation_count.toLocaleString()} frames
                </span>
                <span className="text-[var(--text-faint)]">·</span>
                <span className="font-mono tabular-nums">
                  {(activeRun.total_time_ms / 1000).toFixed(3)} s
                </span>
              </>
            ) : (
              <>
                <span className="font-mono tabular-nums">{totalRuns}</span> runs in local store
                <span className="text-[var(--text-faint)]">·</span>
                Seed the synthetic circuit or upload Openplanet / TMDojo telemetry
              </>
            )}
          </p>
        </div>

        <div className="flex items-center gap-2">
          <label htmlFor="spatial-resolution" className="text-[10.5px] font-medium text-[var(--text-muted)]">
            Grid
          </label>
          <select
            id="spatial-resolution"
            value={stepM}
            onChange={(e) => onChangeStepM(Number(e.target.value))}
            className="vk-select h-8 min-h-0 w-[76px] px-2 font-mono text-[11px]"
          >
            <option value={1}>1 m</option>
            <option value={2}>2 m</option>
            <option value={5}>5 m</option>
          </select>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={handleSeedSuite}
          disabled={seedMut.isPending}
          className="vk-btn vk-btn-primary"
        >
          <FlaskConical strokeWidth={1.8} className="h-3.5 w-3.5" aria-hidden="true" />
          {seedMut.isPending ? "Seeding…" : "Seed M1 baseline suite"}
        </button>

        <button
          type="button"
          aria-expanded={uploadOpen}
          aria-controls="telemetry-upload-drawer"
          onClick={() => setUploadOpen((prev) => !prev)}
          className="vk-btn vk-btn-secondary"
        >
          <Upload strokeWidth={1.7} className="h-3.5 w-3.5 text-[var(--text-muted)]" aria-hidden="true" />
          <span>Upload telemetry</span>
          {uploadOpen ? (
            <ChevronUp className="h-3.5 w-3.5 text-[var(--text-muted)]" aria-hidden="true" />
          ) : (
            <ChevronDown className="h-3.5 w-3.5 text-[var(--text-muted)]" aria-hidden="true" />
          )}
        </button>

        <span className="mx-1 hidden h-5 w-px bg-[var(--border-subtle)] sm:block" aria-hidden="true" />
        <span className="hidden text-[10px] font-semibold uppercase tracking-[0.07em] text-[var(--text-faint)] sm:inline">
          Practice scenarios
        </span>

        <button
          type="button"
          onClick={() => handleSeedExtra("ref_alt_line")}
          disabled={seedMut.isPending}
          className="vk-btn vk-btn-ghost vk-btn-sm"
        >
          <Plus strokeWidth={1.8} className="h-3.5 w-3.5 text-[var(--text-muted)]" aria-hidden="true" />
          Alt fast line
        </button>

        <button
          type="button"
          onClick={() => handleSeedExtra("route_divergence")}
          disabled={seedMut.isPending}
          className="vk-btn vk-btn-ghost vk-btn-sm"
        >
          <GitBranch strokeWidth={1.7} className="h-3.5 w-3.5 text-[var(--text-muted)]" aria-hidden="true" />
          Corridor exit
        </button>
      </div>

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
    </section>
  );
}
