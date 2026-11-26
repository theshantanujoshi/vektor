import { useEffect, useState } from "react";
import { Activity, AlertTriangle } from "lucide-react";
import { ApiClientError } from "./api/client";
import {
  useAnalyzeMutation,
  useHealth,
  useProjection,
  usePublicSources,
  useRuns,
  useWeaknesses,
} from "./api/queries";
import { AttributionPanel } from "./components/AttributionPanel";
import { HypothesisWorkbench } from "./components/HypothesisWorkbench";
import { RunIntakeBar } from "./components/RunIntakeBar";
import { RunSelectorSidebar } from "./components/RunSelectorSidebar";
import { SegmentScorecardsPanel } from "./components/SegmentScorecardsPanel";
import { SpatialTelemetryCharts } from "./components/SpatialTelemetryCharts";
import { TrackCorridorMap } from "./components/TrackCorridorMap";
import { WeaknessHistoryPanel } from "./components/WeaknessHistoryPanel";
import { useSyncedProgress } from "./hooks/useSyncedProgress";

export function App() {
  const [selectedCompKey, setSelectedCompKey] = useState<string | null>(null);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [bannerError, setBannerError] = useState<string | null>(null);
  const [analyzeError, setAnalyzeError] = useState<string | null>(null);

  const { hoveredS, setHoveredS, selectedSegmentId, toggleSegment } = useSyncedProgress();

  const healthQ = useHealth();
  const runsQ = useRuns();
  const runs = runsQ.data?.runs ?? [];
  const groups = runsQ.data?.comparability_groups ?? [];

  useEffect(() => {
    if (!selectedRunId && runs.length > 0) {
      const firstPlayer = runs.find((r) => !r.is_reference) ?? runs[0];
      setSelectedRunId(firstPlayer.run_id);
    }
  }, [runs, selectedRunId]);

  const activeRun = runs.find((r) => r.run_id === selectedRunId) ?? null;
  const activeCompKey = activeRun?.comparability_key ?? selectedCompKey ?? undefined;

  const projQ = useProjection(selectedRunId);
  const weaknessesQ = useWeaknesses(activeCompKey, activeRun?.player_id ?? "local_player");
  const publicQ = usePublicSources();
  const analyzeMut = useAnalyzeMutation();

  const handleAnalyze = async () => {
    if (!selectedRunId) return;
    setAnalyzeError(null);
    try {
      await analyzeMut.mutateAsync({ runId: selectedRunId });
    } catch (err) {
      setAnalyzeError(
        err instanceof ApiClientError ? `${err.code}: ${err.message}` : String(err),
      );
    }
  };

  const comparablePlayerRuns = activeRun
    ? runs.filter(
        (r) =>
          !r.is_reference &&
          r.comparability_key === activeRun.comparability_key &&
          r.run_id !== activeRun.run_id,
      )
    : [];

  return (
    <div className="flex min-h-screen flex-col bg-[#0b0f14] text-slate-100">
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 bg-[#0f151e] px-4 py-2.5">
        <div className="flex items-center gap-2.5">
          <Activity className="h-5 w-5 text-sky-400" aria-hidden="true" />
          <h1 className="text-base font-semibold tracking-tight text-slate-100">RunLens</h1>
          <span className="rounded border border-slate-700 bg-slate-900 px-2 py-0.5 font-mono text-[11px] text-slate-300">
            M1 Frozen Core • Local Projection UI
          </span>
        </div>
        <div className="flex items-center gap-3 font-mono text-xs text-slate-400">
          {healthQ.data && <span>store: {healthQ.data.data_dir}</span>}
          {activeCompKey && (
            <span className="rounded bg-slate-800 px-2 py-0.5 text-slate-200">
              key: {activeCompKey.slice(0, 10)}
            </span>
          )}
        </div>
      </header>

      <RunIntakeBar
        onSelectRun={(runId) => {
          setAnalyzeError(null);
          setSelectedRunId(runId);
        }}
        onError={setBannerError}
      />

      {bannerError && (
        <div
          role="alert"
          className="mx-4 mt-3 flex items-center gap-2 rounded border border-rose-700 bg-rose-950/60 px-3 py-2 text-xs text-rose-200"
        >
          <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{bannerError}</span>
        </div>
      )}

      <div className="flex flex-1 flex-col lg:flex-row">
        <RunSelectorSidebar
          runs={runs}
          groups={groups}
          selectedCompKey={selectedCompKey}
          onSelectCompKey={setSelectedCompKey}
          selectedRunId={selectedRunId}
          onSelectRun={(id) => {
            setAnalyzeError(null);
            setSelectedRunId(id);
          }}
          isLoading={runsQ.isLoading}
        />

        <main className="flex-1 space-y-4 overflow-y-auto p-4">
          {!selectedRunId ? (
            <div
              role="status"
              className="rounded border border-dashed border-slate-700 bg-[#10161f] p-10 text-center"
            >
              <h2 className="text-sm font-semibold text-slate-200">
                No run selected yet
              </h2>
              <p className="mt-1 text-xs text-slate-400">
                Upload an Openplanet JSONL / TMDojo CSV/JSON file or click{" "}
                <strong className="text-emerald-300">Seed M1 Baseline Suite</strong> to walk
                through ingest, spatial analysis, attribution, and hypothesis verification.
              </p>
            </div>
          ) : projQ.isLoading ? (
            <div className="space-y-3" aria-busy="true" aria-label="Loading spatial projection">
              <div className="h-64 animate-pulse rounded bg-slate-800/60" />
              <div className="h-48 animate-pulse rounded bg-slate-800/60" />
            </div>
          ) : projQ.error ? (
            <div
              role="alert"
              className="rounded border border-rose-700 bg-rose-950/50 p-4 text-xs text-rose-200"
            >
              Failed to project run:{" "}
              {projQ.error instanceof ApiClientError
                ? `${projQ.error.code}: ${projQ.error.message}`
                : String(projQ.error)}
            </div>
          ) : projQ.data ? (
            <>
              {projQ.data.track && (
                <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
                  <div className="xl:col-span-5">
                    <TrackCorridorMap
                      track={projQ.data.track}
                      aligned={projQ.data.aligned}
                      attributions={projQ.data.attributions}
                      hoveredS={hoveredS}
                      onHoverS={setHoveredS}
                      selectedSegmentId={selectedSegmentId}
                      onSelectSegment={toggleSegment}
                    />
                  </div>
                  <div className="xl:col-span-7">
                    {projQ.data.aligned && (
                      <SpatialTelemetryCharts
                        aligned={projQ.data.aligned}
                        segments={projQ.data.track.segments}
                        hoveredS={hoveredS}
                        onHoverS={setHoveredS}
                        selectedSegmentId={selectedSegmentId}
                        onSelectSegment={toggleSegment}
                      />
                    )}
                  </div>
                </div>
              )}

              {!projQ.data.track && (
                <div
                  role="status"
                  className="rounded border border-amber-700/60 bg-amber-950/30 p-3 text-xs text-amber-200"
                >
                  No comparable reference runs found for comparability key{" "}
                  <span className="font-mono">{projQ.data.run.comparability_key}</span>. Ingest at
                  least one reference run on this map/ruleset to align and visualize trajectories.
                </div>
              )}

              <SegmentScorecardsPanel
                outcomes={projQ.data.segment_outcomes}
                selectedSegmentId={selectedSegmentId}
                onSelectSegment={toggleSegment}
              />

              <AttributionPanel
                run={projQ.data.run}
                report={projQ.data.report}
                attributions={projQ.data.attributions}
                selectedSegmentId={selectedSegmentId}
                onSelectSegment={toggleSegment}
                onAnalyze={handleAnalyze}
                isAnalyzing={analyzeMut.isPending}
                analyzeError={analyzeError}
              />

              <HypothesisWorkbench
                hypotheses={projQ.data.hypotheses}
                comparablePlayerRuns={comparablePlayerRuns}
                selectedSegmentId={selectedSegmentId}
              />

              <WeaknessHistoryPanel
                weaknesses={weaknessesQ.data}
                publicSources={publicQ.data ?? []}
              />
            </>
          ) : null}
        </main>
      </div>
    </div>
  );
}

export default App;
