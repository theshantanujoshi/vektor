import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Database,
  Gauge,
  Menu,
  RefreshCw,
  Search,
  Sparkles,
  X,
} from "lucide-react";
import { ApiClientError } from "./api/client";
import {
  useAnalyzeMutation,
  useHealth,
  useHypothesesNarrationsMap,
  useNarrateHypothesisMutation,
  useNarrateRunMutation,
  useNarratorStatus,
  useProjection,
  usePublicSources,
  useRunNarrations,
  useRuns,
  useWatcherStatus,
  useWeaknesses,
} from "./api/queries";
import { AttributionPanel } from "./components/AttributionPanel";
import { HypothesisWorkbench } from "./components/HypothesisWorkbench";
import { NarratorConfigPanel } from "./components/NarratorConfigPanel";
import { OverlayPreviewPanel } from "./components/OverlayPreviewPanel";
import { RunIntakeBar } from "./components/RunIntakeBar";
import { RunSelectorSidebar, type DashboardSection } from "./components/RunSelectorSidebar";
import { SegmentScorecardsPanel } from "./components/SegmentScorecardsPanel";
import { SpatialTelemetryCharts } from "./components/SpatialTelemetryCharts";
import { TrackCorridorMap } from "./components/TrackCorridorMap";
import { WatcherManagerPanel } from "./components/WatcherManagerPanel";
import { WeaknessHistoryPanel } from "./components/WeaknessHistoryPanel";
import { useSyncedProgress } from "./hooks/useSyncedProgress";

const SECTION_LABELS: Record<DashboardSection, string> = {
  overview: "Overview",
  telemetry: "Corridor & Telemetry",
  attributions: "Attributions & Scorecards",
  hypotheses: "Hypotheses & Verification",
  history: "History & Licensing",
};

export function App() {
  const searchInputRef = useRef<HTMLInputElement>(null);
  const queryClient = useQueryClient();
  const lastWatcherRevRef = useRef<number | null>(null);
  const lastIngestedRef = useRef<number | null>(null);
  const [selectedCompKey, setSelectedCompKey] = useState<string | null>(null);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [activeSection, setActiveSection] = useState<DashboardSection>("overview");
  const [searchQuery, setSearchQuery] = useState("");
  const [stepM, setStepM] = useState(1);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [watcherPanelOpen, setWatcherPanelOpen] = useState(false);
  const [overlayPanelOpen, setOverlayPanelOpen] = useState(false);
  const [narratorPanelOpen, setNarratorPanelOpen] = useState(false);
  const [bannerError, setBannerError] = useState<string | null>(null);
  const [analyzeError, setAnalyzeError] = useState<string | null>(null);
  const [narrateError, setNarrateError] = useState<string | null>(null);
  const [narratingHypId, setNarratingHypId] = useState<string | null>(null);

  const { hoveredS, setHoveredS, selectedSegmentId, toggleSegment } = useSyncedProgress();

  const healthQ = useHealth();
  const runsQ = useRuns();
  const watcherQ = useWatcherStatus();
  const narratorQ = useNarratorStatus();
  const runs = runsQ.data?.runs ?? [];
  const groups = runsQ.data?.comparability_groups ?? [];

  useEffect(() => {
    const data = watcherQ.data;
    if (!data) return;
    const ingestedCount = data.counts_by_status.ingested ?? 0;
    const revChanged =
      lastWatcherRevRef.current !== null && data.revision !== lastWatcherRevRef.current;
    const countChanged =
      lastIngestedRef.current !== null && ingestedCount !== lastIngestedRef.current;
    lastWatcherRevRef.current = data.revision;
    lastIngestedRef.current = ingestedCount;
    if (revChanged || countChanged) {
      void queryClient.invalidateQueries({ queryKey: ["runs"] });
      void queryClient.invalidateQueries({ queryKey: ["hypotheses"] });
      void queryClient.invalidateQueries({ queryKey: ["weaknesses"] });
    }
  }, [watcherQ.data, queryClient]);

  useEffect(() => {
    if (!selectedRunId && runs.length > 0) {
      const preferred =
        runs.find((r) => !r.is_reference && r.has_attributions) ??
        runs.find((r) => !r.is_reference) ??
        runs[0];
      setSelectedRunId(preferred.run_id);
    }
  }, [runs, selectedRunId]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        searchInputRef.current?.focus();
      } else if (e.key === "Escape" && mobileNavOpen) {
        setMobileNavOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [mobileNavOpen]);

  const activeRun = runs.find((r) => r.run_id === selectedRunId) ?? null;
  const activeCompKey = activeRun?.comparability_key ?? selectedCompKey ?? undefined;

  const projQ = useProjection(selectedRunId, stepM);
  const weaknessesQ = useWeaknesses(activeCompKey, activeRun?.player_id ?? "local_player");
  const publicQ = usePublicSources();
  const analyzeMut = useAnalyzeMutation();
  const narrateRunMut = useNarrateRunMutation();
  const narrateHypMut = useNarrateHypothesisMutation();

  const runNarrationsQ = useRunNarrations(
    selectedRunId,
    Boolean(selectedRunId && (projQ.data?.attributions.length ?? 0) > 0),
  );
  const hypIdsForNarrations = (projQ.data?.hypotheses ?? []).map((h) => h.hypothesis_id);
  const narrationsByHypothesis = useHypothesesNarrationsMap(hypIdsForNarrations);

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

  const handleNarrateRun = async (force = false) => {
    if (!selectedRunId) return;
    setNarrateError(null);
    try {
      await narrateRunMut.mutateAsync({ runId: selectedRunId, payload: { force } });
    } catch (err) {
      setNarrateError(
        err instanceof ApiClientError ? `${err.code}: ${err.message}` : String(err),
      );
    }
  };

  const handleNarrateHypothesis = async (hypothesisId: string, force = false) => {
    setNarratingHypId(hypothesisId);
    setBannerError(null);
    try {
      await narrateHypMut.mutateAsync({ hypothesisId, payload: { force } });
    } catch (err) {
      setBannerError(
        err instanceof ApiClientError ? `${err.code}: ${err.message}` : String(err),
      );
    } finally {
      setNarratingHypId(null);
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

  const projection = projQ.data;
  const orderBySegment = new Map(
    (projection?.attributions ?? []).map((a, idx) => [a.segment_id, idx]),
  );
  const orderedHypotheses = [...(projection?.hypotheses ?? [])].sort((a, b) => {
    const rankA = orderBySegment.get(a.segment_id) ?? Number.MAX_SAFE_INTEGER;
    const rankB = orderBySegment.get(b.segment_id) ?? Number.MAX_SAFE_INTEGER;
    return rankA - rankB;
  });
  const showTelemetry = activeSection === "overview" || activeSection === "telemetry";
  const showScorecards =
    activeSection === "overview" ||
    activeSection === "telemetry" ||
    activeSection === "attributions";
  const showAttributions = activeSection === "overview" || activeSection === "attributions";
  const showHypotheses = activeSection === "overview" || activeSection === "hypotheses";
  const showHistory = activeSection === "overview" || activeSection === "history";

  return (
    <div className="flex min-h-[100dvh] bg-[#FBFBFC] text-[#111827]">
      {mobileNavOpen && (
        <div
          aria-hidden="true"
          onClick={() => setMobileNavOpen(false)}
          className="fixed inset-0 z-30 bg-[#111827]/25 lg:hidden"
        />
      )}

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
        activeSection={activeSection}
        onSelectSection={setActiveSection}
        attributionCount={projection?.attributions.length ?? 0}
        hypothesisCount={projection?.hypotheses.length ?? 0}
        searchQuery={searchQuery}
        isLoading={runsQ.isLoading}
        mobileOpen={mobileNavOpen}
        onCloseMobile={() => setMobileNavOpen(false)}
      />

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-16 items-center justify-between gap-3 border-b border-[#E6E8EE] bg-white px-4 sm:px-6 lg:px-8">
          <div className="flex min-w-0 flex-1 items-center gap-3">
            <button
              type="button"
              onClick={() => setMobileNavOpen(true)}
              aria-label="Open navigation menu"
              className="vk-btn flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-[#E6E8EE] bg-[#F8F9FB] text-[#374151] hover:bg-[#F2F4F7] lg:hidden"
            >
              <Menu className="h-4 w-4" aria-hidden="true" />
            </button>

            <div className="relative flex w-full max-w-md items-center">
              <Search
                strokeWidth={1.65}
                className="pointer-events-none absolute left-3 h-4 w-4 text-[#5C6470]"
                aria-hidden="true"
              />
              <label htmlFor="global-search" className="sr-only">
                Search runs, maps, or drivers
              </label>
              <input
                id="global-search"
                ref={searchInputRef}
                type="search"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search runs, maps, or player ID…"
                className={`w-full rounded-full border border-[#E6E8EE] bg-[#F8F9FB] py-1.5 pl-9 text-base text-[#111827] placeholder:text-[#5C6470] focus:border-[#4B5CE7] focus:bg-white sm:text-[13px] ${
                  searchQuery ? "pr-10" : "pr-4 sm:pr-14"
                }`}
              />
              {searchQuery ? (
                <button
                  type="button"
                  onClick={() => setSearchQuery("")}
                  aria-label="Clear search"
                  className="vk-btn absolute right-2 flex h-7 w-7 items-center justify-center rounded-full text-[#5C6470] hover:bg-[#E6E8EE] hover:text-[#111827]"
                >
                  <X className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              ) : (
                <kbd className="vk-keycap pointer-events-none absolute right-2.5 hidden sm:inline-block">
                  ⌘ K
                </kbd>
              )}
            </div>
          </div>

          <div className="flex shrink-0 items-center gap-2 text-xs text-[#4B5563]">
            {watcherQ.data && (() => {
              const w = watcherQ.data;
              const failedCount = w.counts_by_status.failed ?? 0;
              const isPaused = w.state === "paused";
              const isRunning = w.mode !== "disabled" && !isPaused && w.state !== "error";
              const dotCls =
                failedCount > 0 || w.state === "error"
                  ? "bg-[#E11D48]"
                  : isRunning
                    ? "bg-[#10B981]"
                    : isPaused
                      ? "bg-[#F59E0B]"
                      : "bg-[#9CA3AF]";
              const labelText =
                w.mode === "external"
                  ? `Watcher: External (${w.sources.length})`
                  : w.mode === "embedded"
                    ? isPaused
                      ? "Watcher: Paused"
                      : `Watcher: Active (${w.sources.length})`
                    : "Watcher: Off";
              return (
                <button
                  type="button"
                  aria-expanded={watcherPanelOpen}
                  aria-controls="watcher-manager-panel"
                  onClick={() => setWatcherPanelOpen((prev) => !prev)}
                  className="vk-btn inline-flex min-h-[32px] items-center gap-1.5 rounded-full border border-[#E6E8EE] bg-[#F8F9FB] px-3 py-1 text-[11px] font-medium text-[#111827] hover:bg-[#F2F4F7]"
                >
                  <span className={`h-2 w-2 shrink-0 rounded-full ${dotCls}`} aria-hidden="true" />
                  <span className="whitespace-nowrap font-mono tabular-nums">{labelText}</span>
                  {failedCount > 0 && (
                    <span className="rounded-full bg-[#FFF1F2] px-1.5 py-0.5 font-mono text-[10px] font-semibold text-[#9F1239] tabular-nums">
                      {failedCount} failed
                    </span>
                  )}
                </button>
              );
            })()}
            <button
              type="button"
              aria-expanded={overlayPanelOpen}
              aria-controls="overlay-preview-panel"
              onClick={() => setOverlayPanelOpen((prev) => !prev)}
              className={`vk-btn inline-flex min-h-[32px] items-center gap-1.5 rounded-full border px-3 py-1 text-[11px] font-medium transition-colors ${
                overlayPanelOpen
                  ? "border-[#4B5CE7] bg-[#EEF2FF] text-[#3730A3]"
                  : "border-[#E6E8EE] bg-[#F8F9FB] text-[#111827] hover:bg-[#F2F4F7]"
              }`}
            >
              <Gauge className="h-3.5 w-3.5 text-[#4B5CE7]" aria-hidden="true" />
              <span>Overlay HUD</span>
            </button>
            {narratorQ.data?.status_code && (() => {
              const ns = narratorQ.data;
              const isReady = ns.status_code === "ready";
              const isWarn =
                ns.status_code === "model_not_configured" ||
                ns.status_code === "model_unavailable";
              const dotCls = isReady
                ? "bg-[#10B981]"
                : isWarn
                  ? "bg-[#F59E0B]"
                  : "bg-[#9CA3AF]";
              const text = isReady
                ? `Local Coach: Ready (${ns.model_id ?? "model"})`
                : ns.status_code === "model_not_configured"
                  ? "Local Coach: Select Model"
                  : ns.status_code === "model_unavailable"
                    ? "Local Coach: Model Missing"
                    : "Local Coach: Offline";
              return (
                <button
                  type="button"
                  aria-expanded={narratorPanelOpen}
                  aria-controls="narrator-config-panel"
                  onClick={() => setNarratorPanelOpen((prev) => !prev)}
                  className={`vk-btn inline-flex min-h-[32px] items-center gap-1.5 rounded-full border px-3 py-1 text-[11px] font-medium transition-colors ${
                    narratorPanelOpen
                      ? "border-[#4B5CE7] bg-[#EEF2FF] text-[#3730A3]"
                      : "border-[#E6E8EE] bg-[#F8F9FB] text-[#111827] hover:bg-[#F2F4F7]"
                  }`}
                >
                  <span className={`h-2 w-2 shrink-0 rounded-full ${dotCls}`} aria-hidden="true" />
                  <Sparkles className="h-3 w-3 text-[#4B5CE7]" aria-hidden="true" />
                  <span className="whitespace-nowrap">{text}</span>
                </button>
              );
            })()}
            {activeCompKey && (
              <span className="hidden rounded-full border border-[#E6E8EE] bg-[#F8F9FB] px-2.5 py-1 font-mono text-[11px] font-medium text-[#374151] sm:inline-block">
                key: {activeCompKey.slice(0, 10)}
              </span>
            )}
            {healthQ.data && (
              <span
                title={healthQ.data.data_dir}
                className="hidden max-w-[14rem] items-center gap-1.5 truncate rounded-full border border-[#E6E8EE] bg-[#F8F9FB] px-3 py-1 font-mono text-[11px] font-medium text-[#374151] md:inline-flex"
              >
                <Database className="h-3 w-3 shrink-0 text-[#4B5CE7]" aria-hidden="true" />
                <span className="truncate">store: {healthQ.data.data_dir}</span>
              </span>
            )}
          </div>
        </header>

        <main className="mx-auto w-full max-w-[1360px] flex-1 space-y-5 px-4 py-6 sm:px-6 lg:px-8">
          <RunIntakeBar
            activeRun={activeRun}
            totalRuns={runs.length}
            stepM={stepM}
            onChangeStepM={setStepM}
            onSelectRun={(runId) => {
              setAnalyzeError(null);
              setSelectedRunId(runId);
            }}
            onError={setBannerError}
          />

          {watcherPanelOpen && watcherQ.data && (
            <WatcherManagerPanel
              status={watcherQ.data}
              onSelectRun={(runId) => {
                setAnalyzeError(null);
                setSelectedRunId(runId);
              }}
              onClose={() => setWatcherPanelOpen(false)}
            />
          )}

          {overlayPanelOpen && (
            <OverlayPreviewPanel
              activeRun={activeRun}
              hypotheses={orderedHypotheses}
              onHoverS={setHoveredS}
              onClose={() => setOverlayPanelOpen(false)}
            />
          )}

          {narratorPanelOpen && narratorQ.data?.status_code && (
            <NarratorConfigPanel
              status={narratorQ.data}
              onRefresh={() => void narratorQ.refetch()}
              onClose={() => setNarratorPanelOpen(false)}
            />
          )}

          {activeSection !== "overview" && (
            <div className="flex items-center justify-between rounded-[10px] border border-[#E6E8EE] bg-white px-3.5 py-2 text-xs">
              <span className="text-[#4B5563]">
                View: <strong className="text-[#111827]">{SECTION_LABELS[activeSection]}</strong>
              </span>
              <button
                type="button"
                onClick={() => setActiveSection("overview")}
                className="font-medium text-[#4B5CE7] hover:underline"
              >
                Show all overview cards
              </button>
            </div>
          )}

          {runsQ.error && (
            <div
              role="alert"
              className="flex flex-wrap items-center justify-between gap-3 rounded-[10px] border border-[#FECDD3] bg-[#FFF1F2] px-4 py-3 text-xs text-[#9F1239]"
            >
              <span className="flex items-center gap-2">
                <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>
                  Failed to load local run inventory:{" "}
                  {runsQ.error instanceof ApiClientError
                    ? `${runsQ.error.code}: ${runsQ.error.message}`
                    : String(runsQ.error)}
                </span>
              </span>
              <button
                type="button"
                onClick={() => void runsQ.refetch()}
                className="vk-btn inline-flex min-h-[30px] items-center gap-1 rounded-full bg-[#9F1239] px-3 py-1 text-xs font-medium text-white hover:bg-[#881337]"
              >
                <RefreshCw className="h-3 w-3" aria-hidden="true" />
                Retry
              </button>
            </div>
          )}

          {bannerError && (
            <div
              role="alert"
              className="flex items-center justify-between gap-3 rounded-[10px] border border-[#FECDD3] bg-[#FFF1F2] px-3.5 py-2.5 text-xs text-[#9F1239]"
            >
              <span className="flex items-center gap-2">
                <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{bannerError}</span>
              </span>
              <button
                type="button"
                onClick={() => setBannerError(null)}
                aria-label="Dismiss alert"
                className="flex h-7 w-7 items-center justify-center rounded hover:bg-[#FFE4E6]"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>
          )}

          {!selectedRunId ? (
            <div
              role="status"
              className="vk-card border-dashed border-[#D5D9E2] p-8 sm:p-10"
            >
              <div className="mx-auto max-w-xl text-center">
                <h2 className="text-base font-semibold text-[#111827]">
                  No run selected yet
                </h2>
                <p className="vk-prose mt-1.5 text-xs leading-relaxed text-[#4B5563]">
                  Select <strong className="font-semibold text-[#111827]">Seed M1 Baseline Suite</strong>{" "}
                  above to generate the deterministic Trackmania proving circuit, or click{" "}
                  <strong className="font-semibold text-[#111827]">Upload Telemetry</strong> to ingest an
                  Openplanet JSONL or TMDojo CSV/JSON capture.
                </p>
                {/* Hairline workflow steps strip (no nested bordered boxes) */}
                <div className="mt-6 grid grid-cols-2 gap-4 border-t border-[#E6E8EE] pt-5 text-left sm:grid-cols-4">
                  {[
                    ["1. Ingest", "Canonical 60 Hz schema"],
                    ["2. Analyze", "Arc-length track alignment"],
                    ["3. Diagnose", "Ranked causal attributions"],
                    ["4. Verify", "Empirical 95% noise gate"],
                  ].map(([title, desc]) => (
                    <div key={title}>
                      <div className="text-xs font-semibold text-[#111827]">{title}</div>
                      <div className="mt-0.5 text-[11px] text-[#5C6470]">{desc}</div>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          ) : projQ.isLoading ? (
            <div className="space-y-4" aria-busy="true" aria-label="Loading spatial projection">
              <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
                <div className="h-[380px] animate-pulse rounded-[14px] border border-[#E6E8EE] bg-[#F4F5F7] xl:col-span-7" />
                <div className="h-[380px] animate-pulse rounded-[14px] border border-[#E6E8EE] bg-[#F4F5F7] xl:col-span-5" />
              </div>
              <div className="h-52 animate-pulse rounded-[14px] border border-[#E6E8EE] bg-[#F4F5F7]" />
            </div>
          ) : projQ.error ? (
            <div
              role="alert"
              className="flex flex-wrap items-center justify-between gap-3 rounded-[12px] border border-[#FECDD3] bg-[#FFF1F2] p-4 text-xs text-[#9F1239]"
            >
              <span>
                Failed to project run:{" "}
                {projQ.error instanceof ApiClientError
                  ? `${projQ.error.code}: ${projQ.error.message}`
                  : String(projQ.error)}
              </span>
              <button
                type="button"
                onClick={() => void projQ.refetch()}
                className="vk-btn inline-flex min-h-[30px] items-center gap-1 rounded-full bg-[#9F1239] px-3 py-1 text-xs font-medium text-white hover:bg-[#881337]"
              >
                <RefreshCw className="h-3 w-3" aria-hidden="true" />
                Retry projection
              </button>
            </div>
          ) : projection ? (
            <>
              {!projection.track && showTelemetry && (
                <div
                  role="status"
                  className="rounded-[12px] border border-[#FDE68A] bg-[#FFFBEB] p-3.5 text-xs text-[#92400E]"
                >
                  No comparable reference runs found for comparability key{" "}
                  <span className="font-mono font-semibold">{projection.run.comparability_key}</span>.
                  Ingest at least one reference run on this map/ruleset to align and visualize
                  trajectories.
                </div>
              )}

              {projection.track && showTelemetry && (
                <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
                  <div className="xl:col-span-7">
                    {projection.aligned && (
                      <SpatialTelemetryCharts
                        aligned={projection.aligned}
                        segments={projection.track.segments}
                        hoveredS={hoveredS}
                        onHoverS={setHoveredS}
                        selectedSegmentId={selectedSegmentId}
                        onSelectSegment={toggleSegment}
                      />
                    )}
                  </div>
                  <div className="xl:col-span-5">
                    <TrackCorridorMap
                      track={projection.track}
                      aligned={projection.aligned}
                      attributions={projection.attributions}
                      hoveredS={hoveredS}
                      onHoverS={setHoveredS}
                      selectedSegmentId={selectedSegmentId}
                      onSelectSegment={toggleSegment}
                    />
                  </div>
                </div>
              )}

              {showScorecards && (
                <SegmentScorecardsPanel
                  outcomes={projection.segment_outcomes}
                  selectedSegmentId={selectedSegmentId}
                  onSelectSegment={toggleSegment}
                />
              )}

              {showAttributions && (
                <AttributionPanel
                  run={projection.run}
                  report={projection.report}
                  attributions={projection.attributions}
                  selectedSegmentId={selectedSegmentId}
                  onSelectSegment={toggleSegment}
                  onAnalyze={handleAnalyze}
                  isAnalyzing={analyzeMut.isPending}
                  analyzeError={analyzeError}
                  latestNarration={runNarrationsQ.data?.[0] ?? null}
                  onNarrate={(force) => void handleNarrateRun(Boolean(force))}
                  isNarrating={narrateRunMut.isPending}
                  narrateError={narrateError}
                />
              )}

              {showHypotheses && (
                <HypothesisWorkbench
                  hypotheses={orderedHypotheses}
                  comparablePlayerRuns={comparablePlayerRuns}
                  selectedSegmentId={selectedSegmentId}
                  narrationsByHypothesis={narrationsByHypothesis}
                  onNarrateHypothesis={(hid, force) => void handleNarrateHypothesis(hid, Boolean(force))}
                  narratingHypothesisId={narratingHypId}
                />
              )}

              {showHistory && (
                <WeaknessHistoryPanel
                  weaknesses={weaknessesQ.data}
                  publicSources={publicQ.data ?? []}
                />
              )}
            </>
          ) : null}
        </main>
      </div>
    </div>
  );
}

export default App;
