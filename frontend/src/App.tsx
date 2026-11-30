import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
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
    <div className="flex min-h-[100dvh] bg-[var(--bg-canvas)] text-[var(--text-primary)]">
      {mobileNavOpen && (
        <div
          aria-hidden="true"
          onClick={() => setMobileNavOpen(false)}
          className="fixed inset-0 z-30 bg-[#0f172a]/30 backdrop-blur-[1px] lg:hidden"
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
        dataDir={healthQ.data?.data_dir}
      />

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 flex h-14 items-center justify-between gap-3 border-b border-[var(--border-subtle)] bg-[var(--bg-surface)] px-4 sm:px-6 lg:px-8">
          <div className="flex min-w-0 flex-1 items-center gap-2.5">
            <button
              type="button"
              onClick={() => setMobileNavOpen(true)}
              aria-label="Open navigation menu"
              className="vk-icon-btn h-8 w-8 shrink-0 lg:hidden"
            >
              <Menu className="h-4 w-4" aria-hidden="true" />
            </button>

            <div className="relative flex w-full max-w-sm items-center">
              <Search
                strokeWidth={1.7}
                className="pointer-events-none absolute left-3 h-3.5 w-3.5 text-[var(--text-muted)]"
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
                className={`h-8 w-full rounded-[var(--radius-control)] border border-[var(--border-subtle)] bg-[var(--bg-well)] pl-9 text-base text-[var(--text-primary)] placeholder:text-[var(--text-faint)] transition-colors focus:border-[var(--accent)] focus:bg-white focus:outline-none sm:text-[12px] ${
                  searchQuery ? "pr-10" : "pr-4 sm:pr-14"
                }`}
              />
              {searchQuery ? (
                <button
                  type="button"
                  onClick={() => setSearchQuery("")}
                  aria-label="Clear search"
                  className="vk-btn absolute right-1.5 flex h-6 w-6 items-center justify-center rounded-md text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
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

          <div className="flex shrink-0 items-center gap-1.5">
            {watcherQ.data && (() => {
              const w = watcherQ.data;
              const failedCount = w.counts_by_status.failed ?? 0;
              const isPaused = w.state === "paused";
              const isRunning = w.mode !== "disabled" && !isPaused && w.state !== "error";
              const dotCls =
                failedCount > 0 || w.state === "error"
                  ? "bg-[var(--danger)]"
                  : isRunning
                    ? "bg-[var(--success)]"
                    : isPaused
                      ? "bg-[var(--warning)]"
                      : "bg-[var(--text-faint)]";
              const labelText =
                w.mode === "external"
                  ? `External · ${w.sources.length}`
                  : w.mode === "embedded"
                    ? isPaused
                      ? "Paused"
                      : `Watching · ${w.sources.length}`
                    : "Watcher off";
              return (
                <button
                  type="button"
                  aria-expanded={watcherPanelOpen}
                  aria-controls="watcher-manager-panel"
                  aria-label={
                    w.mode === "disabled"
                      ? "Watcher: Off"
                      : isPaused
                        ? "Watcher: Paused"
                        : w.mode === "external"
                          ? `Watcher: External (${w.sources.length})`
                          : `Watcher: Active (${w.sources.length})`
                  }
                  title={`Ingestion watcher — ${labelText}`}
                  onClick={() => setWatcherPanelOpen((prev) => !prev)}
                  className={`vk-btn vk-btn-ghost hidden h-8 min-h-0 px-2.5 text-[11px] xl:inline-flex ${
                    watcherPanelOpen ? "bg-[var(--bg-subtle)] text-[var(--text-primary)]" : ""
                  }`}
                >
                  <span className={`vk-status-dot ${dotCls}`} aria-hidden="true" />
                  <span className="whitespace-nowrap font-mono tabular-nums">{labelText}</span>
                  {failedCount > 0 && (
                    <span className="font-mono text-[10px] font-semibold text-[var(--danger)] tabular-nums">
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
              aria-label="Overlay HUD"
              title="Open the in-game HUD preview"
              onClick={() => setOverlayPanelOpen((prev) => !prev)}
              className={`vk-btn h-8 min-h-0 px-2.5 text-[11px] ${
                overlayPanelOpen
                  ? "border border-[var(--accent-border)] bg-[var(--accent-tint)] text-[var(--accent-active)]"
                  : "vk-btn-ghost"
              }`}
            >
              <Gauge className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />
              <span>HUD</span>
            </button>
            {narratorQ.data?.status_code && (() => {
              const ns = narratorQ.data;
              const isReady = ns.status_code === "ready";
              const isWarn =
                ns.status_code === "model_not_configured" ||
                ns.status_code === "model_unavailable";
              const dotCls = isReady
                ? "bg-[var(--success)]"
                : isWarn
                  ? "bg-[var(--warning)]"
                  : "bg-[var(--text-faint)]";
              const text = isReady
                ? "Local Coach: Ready"
                : ns.status_code === "model_not_configured"
                  ? "Local Coach: Select Model"
                  : ns.status_code === "model_unavailable"
                    ? "Local Coach: Model Missing"
                    : "Local Coach: Offline";
              const modelDetail = isReady && ns.model_id ? ` (${ns.model_id})` : "";
              return (
                <button
                  type="button"
                  aria-expanded={narratorPanelOpen}
                  aria-controls="narrator-config-panel"
                  aria-label={`${text}${modelDetail}`}
                  title={`${text}${modelDetail}`}
                  onClick={() => setNarratorPanelOpen((prev) => !prev)}
                  className={`vk-btn vk-btn-ghost hidden h-8 min-h-0 px-2.5 text-[11px] xl:inline-flex ${
                    narratorPanelOpen ? "bg-[var(--bg-subtle)] text-[var(--text-primary)]" : ""
                  }`}
                >
                  <span className={`vk-status-dot ${dotCls}`} aria-hidden="true" />
                  <Sparkles className="h-3 w-3 text-[var(--accent)]" aria-hidden="true" />
                  <span className="max-w-[12rem] truncate whitespace-nowrap">{text}</span>
                </button>
              );
            })()}
          </div>
        </header>

        <main className="mx-auto w-full max-w-[1320px] flex-1 space-y-5 px-4 py-5 sm:px-6 lg:px-8 lg:py-6">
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
            <div className="flex items-center justify-between gap-3 border-b border-[var(--border-subtle)] pb-2">
              <span className="vk-eyebrow">
                Workspace <span className="px-1 text-[var(--text-faint)]">/</span>{" "}
                <span className="text-[var(--text-secondary)]">{SECTION_LABELS[activeSection]}</span>
              </span>
              <button
                type="button"
                onClick={() => setActiveSection("overview")}
                className="vk-btn vk-btn-ghost vk-btn-xs text-[var(--accent)]"
              >
                Show all overview cards
              </button>
            </div>
          )}

          {runsQ.error && (
            <div
              role="alert"
              className="vk-alert vk-alert-danger flex-wrap items-center justify-between"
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
                className="vk-btn vk-btn-secondary vk-btn-sm border-[var(--danger-border)] bg-white text-[var(--danger)]"
              >
                <RefreshCw className="h-3 w-3" aria-hidden="true" />
                Retry
              </button>
            </div>
          )}

          {bannerError && (
            <div role="alert" className="vk-alert vk-alert-danger items-center justify-between">
              <span className="flex items-center gap-2">
                <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{bannerError}</span>
              </span>
              <button
                type="button"
                onClick={() => setBannerError(null)}
                aria-label="Dismiss alert"
                className="vk-btn flex h-7 w-7 shrink-0 items-center justify-center rounded-md hover:bg-[#fee4e2]"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>
          )}

          {!selectedRunId ? (
            <div
              role="status"
              className="vk-card border-dashed border-[var(--border-strong)] px-6 py-10 sm:px-10 sm:py-12"
            >
              <div className="mx-auto max-w-2xl">
                <div className="vk-eyebrow">No run selected</div>
                <h2 className="mt-2 text-[22px] font-semibold tracking-[-0.02em] text-[var(--text-primary)]">
                  Start with a run
                </h2>
                <p className="vk-prose mt-2 max-w-xl text-[13px] leading-relaxed text-[var(--text-secondary)]">
                  Seed the deterministic Trackmania proving circuit, or ingest an Openplanet
                  JSONL / TMDojo CSV capture to begin alignment, attribution, and hypothesis
                  verification.
                </p>
                <div className="mt-7 grid grid-cols-2 gap-x-6 gap-y-5 border-t border-[var(--border-subtle)] pt-5 text-left sm:grid-cols-4">
                  {[
                    ["01", "Ingest", "Canonical 60 Hz schema"],
                    ["02", "Analyze", "Arc-length track alignment"],
                    ["03", "Diagnose", "Ranked causal attributions"],
                    ["04", "Verify", "Empirical 95% noise gate"],
                  ].map(([num, title, desc]) => (
                    <div key={title} className="border-l border-[var(--border-subtle)] pl-3">
                      <div className="font-mono text-[10px] font-medium text-[var(--text-faint)]">
                        {num}
                      </div>
                      <div className="mt-1 text-[12px] font-semibold text-[var(--text-primary)]">
                        {title}
                      </div>
                      <div className="mt-0.5 text-[11px] leading-snug text-[var(--text-muted)]">
                        {desc}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          ) : projQ.isLoading ? (
            <div className="space-y-4" aria-busy="true" aria-label="Loading spatial projection">
              <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
                <div className="vk-skeleton h-[360px] xl:col-span-7" />
                <div className="vk-skeleton h-[360px] xl:col-span-5" />
              </div>
              <div className="vk-skeleton h-48" />
            </div>
          ) : projQ.error ? (
            <div
              role="alert"
              className="vk-alert vk-alert-danger flex-wrap items-center justify-between"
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
                className="vk-btn vk-btn-secondary vk-btn-sm border-[var(--danger-border)] bg-white text-[var(--danger)]"
              >
                <RefreshCw className="h-3 w-3" aria-hidden="true" />
                Retry projection
              </button>
            </div>
          ) : projection ? (
            <>
              {!projection.track && showTelemetry && (
                <div role="status" className="vk-alert vk-alert-warning">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>
                    No comparable reference runs found for comparability key{" "}
                    <span className="font-mono font-semibold">
                      {projection.run.comparability_key}
                    </span>
                    . Ingest at least one reference run on this map/ruleset to align and
                    visualize trajectories.
                  </span>
                </div>
              )}

              {projection.track && showTelemetry && (
                <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
                  <div className="min-w-0 xl:col-span-7">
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
                  <div className="min-w-0 xl:col-span-5">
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
