import { useRef, useState } from "react";
import { ChevronDown, ChevronUp, FlaskConical, GitBranch, Plus, Upload } from "lucide-react";
import { ApiClientError } from "../api/client";
import { useIngestMutation, useSeedSyntheticMutation } from "../api/queries";
import type { RunSummaryDTO } from "../types/runlens";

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
    : "Telemetry Attribution Workbench";

  return (
    <section
      aria-label="Run session header and ingestion controls"
      className="space-y-4"
    >
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-[26px] font-semibold leading-[1.15] tracking-[-0.025em] text-[#111827] sm:text-[28px]">
            {headline}
          </h1>
          <p className="mt-1.5 text-xs text-[#4B5563]">
            {activeRun ? (
              <>
                <span className="font-mono font-medium text-[#111827]">{activeRun.run_id}</span>
                {" • "}
                <span>
                  {activeRun.is_reference ? "Reference run" : `Player: ${activeRun.player_id}`}
                </span>
                {" • "}
                <span className="font-mono tabular-nums">
                  {activeRun.observation_count.toLocaleString()} frames
                </span>
              </>
            ) : (
              <>
                <span className="font-mono tabular-nums">{totalRuns}</span> runs in local store •
                Seed the synthetic circuit or upload Openplanet/TMDojo telemetry
              </>
            )}
          </p>
        </div>

        <div className="flex items-center gap-2">
          <label
            htmlFor="spatial-resolution"
            className="text-xs font-medium text-[#4B5563]"
          >
            Grid step
          </label>
          <select
            id="spatial-resolution"
            value={stepM}
            onChange={(e) => onChangeStepM(Number(e.target.value))}
            className="min-h-[34px] rounded-lg border border-[#D5D9E2] bg-white px-2.5 py-1 font-mono text-base font-medium text-[#111827] hover:border-[#9CA3AF] sm:text-xs"
          >
            <option value={1}>1 m</option>
            <option value={2}>2 m</option>
            <option value={5}>5 m</option>
          </select>
        </div>
      </div>

      {/* Horizontal pill action strip */}
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={handleSeedSuite}
          disabled={seedMut.isPending}
          className="rl-btn inline-flex min-h-[36px] items-center gap-1.5 whitespace-nowrap rounded-full bg-[#4B5CE7] px-4 py-2 text-[13px] font-medium text-white hover:bg-[#3F4FD6] disabled:cursor-not-allowed disabled:opacity-55"
        >
          <FlaskConical strokeWidth={1.75} className="h-3.5 w-3.5" aria-hidden="true" />
          {seedMut.isPending ? "Seeding…" : "Seed M1 Baseline Suite"}
        </button>

        <button
          type="button"
          aria-expanded={uploadOpen}
          aria-controls="telemetry-upload-drawer"
          onClick={() => setUploadOpen((prev) => !prev)}
          className="rl-btn inline-flex min-h-[36px] items-center gap-1.5 whitespace-nowrap rounded-full border border-[#E6E8EE] bg-[#F2F4F7] px-3.5 py-2 text-[13px] font-medium text-[#111827] hover:bg-[#E7EAF0]"
        >
          <Upload strokeWidth={1.65} className="h-3.5 w-3.5 text-[#4B5563]" aria-hidden="true" />
          <span>Upload Telemetry</span>
          {uploadOpen ? (
            <ChevronUp className="h-3.5 w-3.5 text-[#5C6470]" aria-hidden="true" />
          ) : (
            <ChevronDown className="h-3.5 w-3.5 text-[#5C6470]" aria-hidden="true" />
          )}
        </button>

        <button
          type="button"
          onClick={() => handleSeedExtra("ref_alt_line")}
          disabled={seedMut.isPending}
          className="rl-btn inline-flex min-h-[36px] items-center gap-1 whitespace-nowrap rounded-full bg-[#F2F4F7] px-3.5 py-2 text-[13px] font-medium text-[#111827] hover:bg-[#E7EAF0] disabled:opacity-50"
        >
          <Plus strokeWidth={1.75} className="h-3.5 w-3.5 text-[#4B5563]" aria-hidden="true" />
          Alt Fast Line Ref
        </button>

        <button
          type="button"
          onClick={() => handleSeedExtra("route_divergence")}
          disabled={seedMut.isPending}
          className="rl-btn inline-flex min-h-[36px] items-center gap-1 whitespace-nowrap rounded-full bg-[#F2F4F7] px-3.5 py-2 text-[13px] font-medium text-[#111827] hover:bg-[#E7EAF0] disabled:opacity-50"
        >
          <GitBranch strokeWidth={1.65} className="h-3.5 w-3.5 text-[#4B5563]" aria-hidden="true" />
          Corridor Exit Run
        </button>
      </div>

      {uploadOpen && (
        <form
          id="telemetry-upload-drawer"
          onSubmit={handleUpload}
          className="rl-card grid grid-cols-1 gap-3.5 p-4 sm:grid-cols-2 lg:grid-cols-6"
        >
          <div className="sm:col-span-2">
            <label
              htmlFor="telemetry-file"
              className="block text-xs font-medium text-[#374151]"
            >
              Telemetry file (.jsonl, .ndjson, .csv, .json)
            </label>
            <input
              id="telemetry-file"
              ref={fileInputRef}
              type="file"
              accept=".jsonl,.ndjson,.csv,.json"
              onChange={(e) => setSelectedFile(e.target.files?.[0] ?? null)}
              className="mt-1.5 block w-full rounded-lg border border-[#D5D9E2] bg-[#F8F9FB] px-2.5 py-1.5 text-xs text-[#111827] file:mr-2.5 file:rounded-md file:border-0 file:bg-[#111827] file:px-2.5 file:py-1 file:text-xs file:font-medium file:text-white hover:file:bg-[#374151]"
            />
          </div>

          <div>
            <label htmlFor="intake-player-id" className="block text-xs font-medium text-[#374151]">
              Player ID
            </label>
            <input
              id="intake-player-id"
              value={playerId}
              onChange={(e) => setPlayerId(e.target.value)}
              placeholder="local_player…"
              className="mt-1.5 w-full rounded-lg border border-[#D5D9E2] bg-white px-2.5 py-1.5 text-base text-[#111827] sm:text-xs"
            />
          </div>

          <div>
            <label htmlFor="intake-map-uid" className="block text-xs font-medium text-[#374151]">
              Map UID override
            </label>
            <input
              id="intake-map-uid"
              value={mapUid}
              onChange={(e) => setMapUid(e.target.value)}
              placeholder="Optional…"
              className="mt-1.5 w-full rounded-lg border border-[#D5D9E2] bg-white px-2.5 py-1.5 text-base text-[#111827] sm:text-xs"
            />
          </div>

          <div>
            <label htmlFor="intake-ruleset" className="block text-xs font-medium text-[#374151]">
              Ruleset override
            </label>
            <input
              id="intake-ruleset"
              value={ruleset}
              onChange={(e) => setRuleset(e.target.value)}
              placeholder="Optional…"
              className="mt-1.5 w-full rounded-lg border border-[#D5D9E2] bg-white px-2.5 py-1.5 text-base text-[#111827] sm:text-xs"
            />
          </div>

          <div className="flex flex-col justify-between gap-2">
            <label className="mt-1 flex min-h-[28px] cursor-pointer items-center gap-2 text-xs font-medium text-[#374151]">
              <input
                type="checkbox"
                checked={isReference}
                onChange={(e) => setIsReference(e.target.checked)}
                className="h-4 w-4 rounded border-[#D5D9E2] text-[#4B5CE7]"
              />
              Mark as reference run
            </label>
            <button
              type="submit"
              disabled={!selectedFile || ingestMut.isPending}
              className="rl-btn inline-flex min-h-[36px] items-center justify-center gap-1.5 whitespace-nowrap rounded-full bg-[#111827] px-3.5 py-2 text-xs font-medium text-white hover:bg-[#1F2937] disabled:cursor-not-allowed disabled:opacity-45"
            >
              <Upload strokeWidth={1.75} className="h-3.5 w-3.5" aria-hidden="true" />
              {ingestMut.isPending ? "Ingesting…" : "Ingest Telemetry"}
            </button>
          </div>
        </form>
      )}
    </section>
  );
}
