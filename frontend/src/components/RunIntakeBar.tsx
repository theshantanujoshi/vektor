import { useRef, useState } from "react";
import { FlaskConical, Upload } from "lucide-react";
import { useIngestMutation, useSeedSyntheticMutation } from "../api/queries";
import { ApiClientError } from "../api/client";

interface RunIntakeBarProps {
  onSelectRun: (runId: string) => void;
  onError: (msg: string | null) => void;
}

export function RunIntakeBar({ onSelectRun, onError }: RunIntakeBarProps) {
  const fileInputRef = useRef<HTMLInputElement>(null);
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

  return (
    <section
      aria-label="Run ingestion and synthetic scenario controls"
      className="border-b border-slate-800 bg-[#10161f] px-4 py-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <form onSubmit={handleUpload} className="flex flex-wrap items-center gap-2">
          <label className="sr-only" htmlFor="telemetry-file">
            Telemetry file
          </label>
          <input
            id="telemetry-file"
            ref={fileInputRef}
            type="file"
            accept=".jsonl,.ndjson,.csv,.json"
            onChange={(e) => setSelectedFile(e.target.files?.[0] ?? null)}
            className="max-w-56 rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-slate-200 file:mr-2 file:rounded file:border-0 file:bg-slate-800 file:px-2 file:py-1 file:text-xs file:font-medium file:text-slate-100"
          />
          <input
            aria-label="Player ID"
            value={playerId}
            onChange={(e) => setPlayerId(e.target.value)}
            placeholder="player_id"
            className="w-28 rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-slate-200"
          />
          <input
            aria-label="Map UID override"
            value={mapUid}
            onChange={(e) => setMapUid(e.target.value)}
            placeholder="map_uid (opt)"
            className="w-28 rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-slate-200"
          />
          <input
            aria-label="Ruleset override"
            value={ruleset}
            onChange={(e) => setRuleset(e.target.value)}
            placeholder="ruleset (opt)"
            className="w-28 rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-slate-200"
          />
          <label className="flex items-center gap-1.5 text-xs text-slate-300">
            <input
              type="checkbox"
              checked={isReference}
              onChange={(e) => setIsReference(e.target.checked)}
              className="rounded border-slate-700 bg-slate-900"
            />
            Reference
          </label>
          <button
            type="submit"
            disabled={!selectedFile || ingestMut.isPending}
            className="inline-flex items-center gap-1.5 rounded bg-sky-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-sky-500 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Upload className="h-3.5 w-3.5" aria-hidden="true" />
            {ingestMut.isPending ? "Ingesting..." : "Ingest Telemetry"}
          </button>
        </form>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={handleSeedSuite}
            disabled={seedMut.isPending}
            className="inline-flex items-center gap-1.5 rounded border border-emerald-700/70 bg-emerald-950/50 px-3 py-1.5 text-xs font-medium text-emerald-200 hover:bg-emerald-900/60 disabled:opacity-50"
          >
            <FlaskConical className="h-3.5 w-3.5" aria-hidden="true" />
            {seedMut.isPending ? "Seeding..." : "Seed M1 Baseline Suite"}
          </button>
          <button
            type="button"
            onClick={() => handleSeedExtra("ref_alt_line")}
            disabled={seedMut.isPending}
            className="rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-300 hover:bg-slate-800 disabled:opacity-50"
          >
            + Alt Fast Line Ref
          </button>
          <button
            type="button"
            onClick={() => handleSeedExtra("route_divergence")}
            disabled={seedMut.isPending}
            className="rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-300 hover:bg-slate-800 disabled:opacity-50"
          >
            + Corridor Exit Run
          </button>
        </div>
      </div>
    </section>
  );
}
