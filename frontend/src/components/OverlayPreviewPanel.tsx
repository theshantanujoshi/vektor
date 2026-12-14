import { mapLabel, readableText, referenceLabel, rulesetLabel } from "./displayLabels";
import { segmentLabel } from "./segmentLabel";
import { useEffect, useState } from "react";
import { Flag, Pause, Pin, PinOff, Play, RotateCcw, Sparkles, X } from "lucide-react";
import { ApiClientError } from "../api/client";
import {
  useOverlayPrefs,
  useOverlayPreview,
  usePinOverlayMutation,
} from "../api/queries";
import type {
  CoachingHypothesis,
  OverlayFrameState,
  RunSummaryDTO,
} from "../types/vektor";

interface OverlayPreviewPanelProps {
  activeRun: RunSummaryDTO | null;
  hypotheses: CoachingHypothesis[];
  onHoverS?: (s: number | null) => void;
  onClose: () => void;
}

function formatDeltaMs(ms: number | null): { text: string; cls: string } {
  if (ms === null) return { text: "--", cls: "text-[#94a3b8]" };
  const sign = ms >= 0 ? "+" : "-";
  const sec = (Math.abs(ms) / 1000).toFixed(2);
  return {
    text: `${sign}${sec} s`,
    cls: ms <= 0 ? "text-[#34d399]" : "text-[#fb7185]",
  };
}

function formatDeltaKmh(dv: number | null): { text: string; cls: string } {
  if (dv === null) return { text: "--", cls: "text-[#94a3b8]" };
  const sign = dv >= 0 ? "+" : "-";
  return {
    text: `${sign}${Math.abs(dv).toFixed(1)} km/h`,
    cls: dv >= 0 ? "text-[#34d399]" : "text-[#fb7185]",
  };
}

const MODE_TAG_CLS: Record<string, string> = {
  prestart: "border-[#f59e0b]/40 bg-[#f59e0b]/15 text-[#fcd34d]",
  finished: "border-[#94a3b8]/30 bg-[#94a3b8]/15 text-[#cbd5e1]",
  racing: "border-[#60a5fa]/40 bg-[#60a5fa]/15 text-[#93c5fd]",
};

export function OverlayPreviewPanel({
  activeRun,
  hypotheses,
  onHoverS,
  onClose,
}: OverlayPreviewPanelProps) {
  const mapUid = activeRun?.map_or_seed ?? "";
  const compKey = activeRun?.comparability_key ?? "";
  const [selectedHypId, setSelectedHypId] = useState<string>("");
  const [frameIdx, setFrameIdx] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [pinError, setPinError] = useState<string | null>(null);

  const prefsQ = useOverlayPrefs(true);
  const pinMut = usePinOverlayMutation();

  const existingPin = mapUid ? prefsQ.data?.pinned_by_map[mapUid] ?? null : null;
  const effectivePinSameRule =
    existingPin && (!compKey || existingPin.comparability_key === compKey)
      ? existingPin
      : null;

  useEffect(() => {
    setSelectedHypId(effectivePinSameRule?.hypothesis_id ?? "");
  }, [mapUid, compKey, effectivePinSameRule?.hypothesis_id]);

  const previewQ = useOverlayPreview(activeRun?.run_id ?? null, undefined, Boolean(activeRun));
  const preview = previewQ.data;
  const frames: OverlayFrameState[] = preview?.frames ?? [];

  useEffect(() => {
    setFrameIdx(0);
    setPlaying(false);
  }, [activeRun?.run_id, preview?.brief.brief_version]);

  useEffect(() => {
    if (!playing || frames.length <= 1) return;
    const timer = window.setInterval(() => {
      setFrameIdx((prev) => {
        if (prev + 1 >= frames.length) {
          setPlaying(false);
          return prev;
        }
        return prev + 1;
      });
    }, 50);
    return () => window.clearInterval(timer);
  }, [playing, frames.length]);

  const clampedIdx = frames.length > 0 ? Math.min(frameIdx, frames.length - 1) : 0;
  const frame: OverlayFrameState | null = frames[clampedIdx] ?? null;

  useEffect(() => {
    if (onHoverS && frame) {
      onHoverS(frame.s_m);
    }
  }, [frame, onHoverS]);

  const firstCueFrameIdx = frames.findIndex((f) => f.mode === "racing" && f.active_cue !== null);
  const firstFlashFrameIdx = frames.findIndex((f) => f.flash !== null);

  const handlePin = async () => {
    if (!mapUid || !compKey) return;
    setPinError(null);
    try {
      await pinMut.mutateAsync({
        map_uid: mapUid,
        comparability_key: compKey,
        hypothesis_id: selectedHypId || null,
      });
    } catch (err) {
      setPinError(err instanceof ApiClientError ? `${err.code}: ${err.message}` : String(err));
    }
  };

  const handleUnpin = async () => {
    if (!mapUid) return;
    setPinError(null);
    try {
      await pinMut.mutateAsync({ map_uid: mapUid, clear: true });
      setSelectedHypId("");
    } catch (err) {
      setPinError(err instanceof ApiClientError ? `${err.code}: ${err.message}` : String(err));
    }
  };

  const latOffset = frame?.lateral_offset_vs_line_m ?? 0;
  const latBarPct = Math.max(0, Math.min(100, 50 + (latOffset / 5.0) * 50));
  const farOffLine = frame?.lateral_offset_vs_line_m !== null &&
    frame?.lateral_offset_vs_line_m !== undefined &&
    Math.abs(latOffset) > 3.5;
  const deltaT = formatDeltaMs(frame?.delta_ms ?? null);
  const deltaV = formatDeltaKmh(frame?.delta_speed_kmh ?? null);
  const modeTag = frame?.mode ?? "idle";
  const footerNotable =
    frame !== null &&
    (frame.respawn_resets > 0 || preview?.brief.cues.length === 0);

  return (
    <section
      id="overlay-preview-panel"
      aria-label="Overlay HUD and pinning preview"
      className="vk-card p-5"
    >
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[var(--border-subtle)] pb-4">
        <div className="min-w-0">
          <h2 className="vk-card-title">Recorded HUD preview</h2>
          <p className="vk-card-subtitle max-w-2xl">
            Replay cues from this capture. Pin a hypothesis to use it during your next drive.
          </p>
        </div>

        <div className="flex items-center gap-2">
          {preview && (
            <span className="vk-chip vk-chip-neutral font-mono font-medium">
              {rulesetLabel(preview.brief.ruleset)}
            </span>
          )}
          <button
            type="button"
            onClick={onClose}
            aria-label="Close overlay preview panel"
            className="vk-icon-btn h-8 w-8"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
      </div>

      {!activeRun ? (
        <div
          role="status"
          className="mt-4 rounded-[var(--radius-control)] border border-dashed border-[var(--border-strong)] bg-[var(--bg-well)] px-4 py-8 text-center text-[11.5px] text-[var(--text-secondary)]"
        >
          Select a run to inspect its compiled Openplanet brief, pin focus cues, or replay recorded
          HUD feedback.
        </div>
      ) : (
        <div className="mt-4 grid grid-cols-1 gap-5 lg:grid-cols-2">
          {/* Left: pinning & compiled cues */}
          <div className="min-w-0 space-y-4">
            <div className="vk-inset p-3.5">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <div className="vk-eyebrow">HUD focus · {mapLabel(activeRun.map_name, activeRun.map_or_seed)}</div>
                  <div className="mt-1 font-mono text-[11px] text-[var(--text-secondary)]">
                    {effectivePinSameRule
                      ? `Pinned: ${readableText(hypotheses.find((h) => h.hypothesis_id === effectivePinSameRule.hypothesis_id)?.recommended_drill ?? "Automatic priority")}`
                      : "Unpinned · auto newest active hypothesis"}
                  </div>
                </div>
                {effectivePinSameRule && (
                  <button
                    type="button"
                    onClick={() => void handleUnpin()}
                    disabled={pinMut.isPending}
                    className="vk-btn vk-btn-secondary vk-btn-xs"
                  >
                    <PinOff className="h-3 w-3" aria-hidden="true" />
                    Unpin
                  </button>
                )}
              </div>

              <div className="mt-3 flex flex-col gap-2 sm:flex-row sm:items-center">
                <label htmlFor="overlay-pin-select" className="sr-only">
                  Pinned hypothesis for HUD
                </label>
                <select
                  id="overlay-pin-select"
                  value={selectedHypId}
                  onChange={(e) => setSelectedHypId(e.target.value)}
                  className="vk-select h-8 min-h-0 min-w-0 flex-1 text-[11px]"
                >
                  <option value="">Auto · newest proposed / testing</option>
                  {hypotheses
                    .filter((h) => h.comparability_key === activeRun.comparability_key)
                    .map((h) => (
                      <option key={h.hypothesis_id} value={h.hypothesis_id}>
                        {segmentLabel(h.segment_id)} · {h.status.toUpperCase()} · {readableText(h.recommended_drill).slice(0, 44)}
                      </option>
                    ))}
                </select>
                <button
                  type="button"
                  onClick={() => void handlePin()}
                  disabled={pinMut.isPending || !compKey}
                  className="vk-btn vk-btn-primary vk-btn-sm shrink-0"
                >
                  <Pin className="h-3.5 w-3.5" aria-hidden="true" />
                  Pin to HUD
                </button>
              </div>
              {pinError && (
                <p role="alert" className="mt-2 text-[11px] text-[var(--danger)]">
                  {pinError}
                </p>
              )}
            </div>

            <div>
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <span className="vk-eyebrow">
                  Compiled HUD cues · {preview?.brief.cues.length ?? 0}
                </span>
                {preview && (
                  <span className="font-mono text-[10px] text-[var(--text-muted)]">
                    {referenceLabel(preview.brief.matched_line_id)} · {preview.brief.valid_line_count} valid ·{" "}
                    {preview.brief.lookahead_m} m lookahead
                  </span>
                )}
              </div>

              {previewQ.error ? (
                <div role="alert" className="vk-alert vk-alert-danger">
                  {previewQ.error instanceof ApiClientError
                    ? `${previewQ.error.code}: ${previewQ.error.message}`
                    : String(previewQ.error)}
                </div>
              ) : preview && preview.brief.cues.length === 0 ? (
                <div
                  role="status"
                  className="rounded-[var(--radius-control)] border border-[var(--border-subtle)] bg-[var(--bg-well)] px-3.5 py-3 text-[11px] leading-relaxed text-[var(--text-secondary)]"
                >
                  No active proposed or testing hypotheses for this comparability context.
                  Openplanet still shows pace delta and racing-line offset.
                </div>
              ) : (
                <ul className="space-y-2">
                  {(preview?.brief.cues ?? []).map((cue) => (
                    <li
                      key={cue.hypothesis_id}
                      className="rounded-[var(--radius-control)] border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3 py-2.5"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="text-[11.5px] font-semibold text-[var(--text-primary)]">
                          {segmentLabel(cue.segment_id)}
                        </span>
                        <span className="font-mono text-[10px] text-[var(--accent)]">
                          {cue.cue_start_m.toFixed(0)}→{cue.s_end_m.toFixed(0)} m · +
                          {cue.expected_gain_ms_low.toFixed(0)}–{cue.expected_gain_ms_high.toFixed(0)} ms
                        </span>
                      </div>
                      <div className="mt-1 text-[11.5px] text-[var(--text-secondary)]">
                        {readableText(cue.short_drill)}
                      </div>
                      <div className="mt-1.5 flex flex-wrap gap-1.5 font-mono text-[9.5px] text-[var(--text-muted)]">
                        {cue.predicates.map((p) => (
                          <span
                            key={p.metric_key}
                            className="rounded-[4px] bg-[var(--bg-subtle)] px-1.5 py-0.5"
                          >
                            {p.metric_key} {p.operator} {p.target_low} {p.unit}
                            {!p.live_supported ? " · offline" : ""}
                          </span>
                        ))}
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>

          {/* Right: HUD mirror & replay */}
          <div className="flex min-w-0 flex-col gap-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="vk-eyebrow">Simulated Openplanet HUD</span>
              {frame && (
                <span className="font-mono text-[10px] tabular-nums text-[var(--text-muted)]">
                  t = {frame.t_ms} ms · respawns {frame.respawn_resets}
                </span>
              )}
            </div>

            <div
              data-testid="overlay-hud-widget"
              className="min-w-0 overflow-hidden rounded-[var(--radius-control)] border border-[#35445b] bg-[#101720] text-[#f8fafc]"
            >
              <div className="flex items-center justify-between gap-2 px-3.5 pb-1 pt-2.5">
                <div className="flex min-w-0 items-center gap-2">
                  <span
                    className={`shrink-0 rounded-[4px] border px-1.5 py-0.5 font-mono text-[9px] font-bold uppercase tracking-[0.04em] ${
                      MODE_TAG_CLS[modeTag] ?? MODE_TAG_CLS.racing
                    }`}
                  >
                    {modeTag}
                  </span>
                  <span className="truncate text-[11px] font-medium text-[#e2e8f0]">
                    {mapLabel(preview?.brief.map_name ?? activeRun.map_name, activeRun.map_or_seed)}
                  </span>
                </div>
                <span className="shrink-0 font-mono text-[10px] tabular-nums text-[#94a3b8]">
                  {frame?.current_segment_id ? segmentLabel(frame.current_segment_id) : "Whole lap"} · {(frame?.s_m ?? 0).toFixed(0)} m
                </span>
              </div>

              <div className="flex items-end justify-between gap-3 px-3.5 pb-1">
                <div className="min-w-0">
                  <div className="text-[9px] font-medium uppercase tracking-[0.08em] text-[#94a3b8]">
                    Pace Δt
                  </div>
                  <div
                    className={`whitespace-nowrap font-[family-name:var(--timing-face)] text-[38px] font-semibold leading-none tracking-[-0.04em] tabular-nums ${deltaT.cls}`}
                  >
                    {deltaT.text}
                  </div>
                </div>
                <div className="shrink-0 text-right">
                  <div
                    className={`whitespace-nowrap font-mono text-[11.5px] font-semibold tabular-nums ${deltaV.cls}`}
                  >
                    {deltaV.text}
                  </div>
                  <div className="mt-1 whitespace-nowrap font-mono text-[10px] tabular-nums text-[#94a3b8]">
                    {(frame?.speed_kmh ?? 0).toFixed(1)} km/h
                  </div>
                </div>
              </div>

              <div className="px-3.5 pt-1.5">
                <div className="relative h-1.5 w-full rounded-full bg-[#26304a]">
                  <div className="absolute left-1/2 top-[-2px] h-[10px] w-px bg-[#64748b]" />
                  <div
                    className={`absolute top-[-3px] h-3 w-1.5 -translate-x-1/2 rounded-full ${
                      farOffLine ? "bg-[#f59e0b]" : "bg-[#93c5fd]"
                    }`}
                    style={{ left: `${latBarPct}%` }}
                  />
                </div>
                <div className="mt-1 flex items-center justify-between font-mono text-[9.5px] text-[#94a3b8]">
                  <span>Line offset from reference</span>
                  <span className="tabular-nums">
                    {frame?.lateral_offset_vs_line_m !== null &&
                    frame?.lateral_offset_vs_line_m !== undefined
                      ? `${frame.lateral_offset_vs_line_m >= 0 ? "+" : ""}${frame.lateral_offset_vs_line_m.toFixed(2)} m`
                      : "--"}
                  </span>
                </div>
              </div>

              <div className="min-h-[54px] px-3.5 pb-2 pt-1">
                {frame?.flash ? (
                  <div
                    data-testid="hud-flash-banner"
                    className={`border-l-2 pl-2 ${
                      frame.flash.verdict === "passed"
                        ? "border-[#34d399]"
                        : frame.flash.verdict === "missed"
                          ? "border-[#fb7185]"
                          : "border-[#64748b]"
                    }`}
                  >
                    <div
                      className={`flex flex-wrap items-center gap-1.5 font-mono text-[10px] font-bold uppercase ${
                        frame.flash.verdict === "passed"
                          ? "text-[#34d399]"
                          : frame.flash.verdict === "missed"
                            ? "text-[#fb7185]"
                            : "text-[#e2e8f0]"
                      }`}
                    >
                      <Flag className="h-3 w-3 shrink-0" aria-hidden="true" />
                      <span>{frame.flash.verdict}</span>
                      <span className="normal-case text-[#e2e8f0]">
                        {frame.flash.headline.replace(frame.flash.segment_id, segmentLabel(frame.flash.segment_id))}
                      </span>
                    </div>
                    <div className="mt-0.5 text-[10px] leading-snug text-[#cbd5e1]">
                      {frame.flash.detail}
                    </div>
                  </div>
                ) : frame?.active_cue ? (
                  <div
                    data-testid="hud-active-cue"
                    className="border-l-2 border-[#60a5fa] pl-2"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[9.5px] text-[#93c5fd]">
                      <span className="flex items-center gap-1 font-semibold uppercase tracking-[0.05em]">
                        <Sparkles className="h-3 w-3" aria-hidden="true" />
                        Cue · {segmentLabel(frame.active_cue.segment_id)}
                      </span>
                      <span className="tabular-nums">
                        {frame.active_cue.cue_start_m.toFixed(0)}–{frame.active_cue.s_end_m.toFixed(0)} m
                      </span>
                    </div>
                    <div className="mt-0.5 text-[11px] font-medium leading-snug text-[#f1f5f9]">
                      {readableText(frame.active_cue.short_drill)}
                    </div>
                  </div>
                ) : (
                  <div className="text-[10px] text-[#64748b]">
                    Pace delta and line offset against the matched reference.
                  </div>
                )}
              </div>

              {footerNotable && (
                <div className="flex items-center justify-between border-t border-[#26304a] px-3.5 py-1 font-mono text-[9px] text-[#64748b]">
                  <span>
                    {frame.respawn_resets > 0
                      ? `respawns ${frame.respawn_resets}`
                      : "no compiled cues"}
                  </span>
                  <span>{preview ? referenceLabel(preview.brief.matched_line_id) : "Offline"}</span>
                </div>
              )}
            </div>

            {frames.length > 0 && (
              <div className="space-y-2 border-t border-[var(--border-subtle)] pt-3">
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setPlaying((p) => !p)}
                    aria-label={playing ? "Pause HUD replay" : "Play HUD replay"}
                    className="vk-btn vk-btn-primary vk-btn-sm"
                  >
                    {playing ? (
                      <>
                        <Pause className="h-3.5 w-3.5" aria-hidden="true" />
                        Pause
                      </>
                    ) : (
                      <>
                        <Play className="h-3.5 w-3.5" aria-hidden="true" />
                        Play
                      </>
                    )}
                  </button>
                  <input
                    type="range"
                    aria-label="Replay frame timeline"
                    min={0}
                    max={Math.max(0, frames.length - 1)}
                    value={clampedIdx}
                    onChange={(e) => {
                      setPlaying(false);
                      setFrameIdx(Number(e.target.value));
                    }}
                    className="flex-1 accent-[var(--accent)]"
                  />
                  <span className="font-mono text-[10px] tabular-nums text-[var(--text-muted)]">
                    {clampedIdx + 1}/{frames.length}
                  </span>
                </div>

                <div className="flex flex-wrap items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => {
                      setPlaying(false);
                      setFrameIdx(0);
                    }}
                    className="vk-btn vk-btn-secondary vk-btn-xs"
                  >
                    <RotateCcw className="h-3 w-3" aria-hidden="true" />
                    Start
                  </button>
                  {firstCueFrameIdx >= 0 && (
                    <button
                      type="button"
                      onClick={() => {
                        setPlaying(false);
                        setFrameIdx(firstCueFrameIdx);
                      }}
                      className="vk-btn vk-btn-accent vk-btn-xs"
                    >
                      Jump to Cue
                    </button>
                  )}
                  {firstFlashFrameIdx >= 0 && (
                    <button
                      type="button"
                      onClick={() => {
                        setPlaying(false);
                        setFrameIdx(firstFlashFrameIdx);
                      }}
                      className="vk-btn vk-btn-accent vk-btn-xs"
                    >
                      Jump to Flash
                    </button>
                  )}
                </div>
              </div>
            )}

            <p className="text-[10px] leading-relaxed text-[var(--text-muted)]">
              Informational offline mirror preview. Openplanet cues never verify or mutate M1
              hypotheses.
            </p>
          </div>
        </div>
      )}
    </section>
  );
}
