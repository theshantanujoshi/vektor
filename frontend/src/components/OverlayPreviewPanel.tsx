import { useEffect, useState } from "react";
import { Flag, Gauge, Pause, Pin, PinOff, Play, RotateCcw, Sparkles, X } from "lucide-react";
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
  if (ms === null) return { text: "--", cls: "text-[#9CA3AF]" };
  const sign = ms >= 0 ? "+" : "-";
  const sec = (Math.abs(ms) / 1000).toFixed(2);
  return {
    text: `${sign}${sec} s`,
    cls: ms <= 0 ? "text-[#34D399]" : "text-[#FB7185]",
  };
}

function formatDeltaKmh(dv: number | null): { text: string; cls: string } {
  if (dv === null) return { text: "--", cls: "text-[#9CA3AF]" };
  const sign = dv >= 0 ? "+" : "-";
  return {
    text: `${sign}${Math.abs(dv).toFixed(1)} km/h`,
    cls: dv >= 0 ? "text-[#34D399]" : "text-[#FB7185]",
  };
}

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
  const deltaT = formatDeltaMs(frame?.delta_ms ?? null);
  const deltaV = formatDeltaKmh(frame?.delta_speed_kmh ?? null);

  return (
    <section
      id="overlay-preview-panel"
      aria-label="Overlay HUD and pinning preview"
      className="rounded-[12px] border border-[#E6E8EE] bg-white p-5 shadow-[0_1px_2px_rgba(16,24,40,0.03)]"
    >
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[#E6E8EE] pb-4">
        <div>
          <div className="flex items-center gap-2">
            <Gauge className="h-4 w-4 text-[#4B5CE7]" aria-hidden="true" />
            <h2 className="text-[15px] font-semibold tracking-tight text-[#111827]">
              Overlay HUD Preview &amp; Pinning
            </h2>
            {preview && (
              <span className="rounded-full border border-[#E6E8EE] bg-[#F8F9FB] px-2 py-0.5 font-mono text-[10px] text-[#4B5563]">
                {preview.brief.ruleset} · brief {preview.brief.brief_version}
              </span>
            )}
          </div>
          <p className="mt-1 text-xs text-[#5C6470]">
            Pin a focus hypothesis for Openplanet and scrub the deterministic M2-C HUD replay without auto-verifying hypotheses.
          </p>
        </div>

        <button
          type="button"
          onClick={onClose}
          aria-label="Close overlay preview panel"
          className="vk-btn flex h-8 w-8 items-center justify-center rounded-lg border border-[#E6E8EE] bg-[#F8F9FB] text-[#4B5563] hover:bg-[#F2F4F7] hover:text-[#111827]"
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </button>
      </div>

      {!activeRun ? (
        <div className="mt-4 rounded-[10px] border border-dashed border-[#D1D5DB] bg-[#F8F9FB] px-4 py-6 text-center text-xs text-[#5C6470]">
          Select a run to inspect its compiled Openplanet brief, pin focus cues, or scrub live HUD feedback.
        </div>
      ) : (
        <div className="mt-4 grid grid-cols-1 gap-5 lg:grid-cols-2">
          {/* Left Column: Pinning & Compiled Cues */}
          <div className="min-w-0 space-y-4">
            <div className="rounded-[10px] border border-[#E6E8EE] bg-[#F8F9FB] p-3.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-[#5C6470]">
                    Map Pinning ({activeRun.map_or_seed})
                  </div>
                  <div className="mt-0.5 font-mono text-[11px] text-[#374151]">
                    {effectivePinSameRule
                      ? `Pinned: ${effectivePinSameRule.hypothesis_id ?? "Auto priority"}`
                      : "Unpinned (auto newest active hypothesis)"}
                  </div>
                </div>
                {effectivePinSameRule && (
                  <button
                    type="button"
                    onClick={() => void handleUnpin()}
                    disabled={pinMut.isPending}
                    className="vk-btn inline-flex items-center gap-1 rounded-full border border-[#E6E8EE] bg-white px-2.5 py-1 text-[11px] font-medium text-[#4B5563] hover:bg-[#F2F4F7]"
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
                  className="min-w-0 flex-1 rounded-lg border border-[#E6E8EE] bg-white px-2.5 py-1.5 text-xs text-[#111827]"
                >
                  <option value="">Auto (Newest PROPOSED / TESTING)</option>
                  {hypotheses
                    .filter((h) => h.comparability_key === activeRun.comparability_key)
                    .map((h) => (
                      <option key={h.hypothesis_id} value={h.hypothesis_id}>
                        {h.segment_id} · {h.status.toUpperCase()} · {h.recommended_drill.slice(0, 44)}
                      </option>
                    ))}
                </select>
                <button
                  type="button"
                  onClick={() => void handlePin()}
                  disabled={pinMut.isPending || !compKey}
                  className="vk-btn inline-flex shrink-0 items-center justify-center gap-1.5 rounded-lg bg-[#4B5CE7] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#3F4ED6] disabled:opacity-50"
                >
                  <Pin className="h-3.5 w-3.5" aria-hidden="true" />
                  Pin to HUD
                </button>
              </div>
              {pinError && (
                <p role="alert" className="mt-2 text-xs text-[#9F1239]">
                  {pinError}
                </p>
              )}
            </div>

            <div>
              <div className="mb-2 flex items-center justify-between text-xs font-medium text-[#374151]">
                <span>Compiled HUD Cues ({preview?.brief.cues.length ?? 0})</span>
                {preview && (
                  <span className="font-mono text-[11px] text-[#5C6470]">
                    line {preview.brief.matched_line_id} ({preview.brief.valid_line_count} valid) ·{" "}
                    {preview.brief.lookahead_m} m lookahead
                  </span>
                )}
              </div>

              {previewQ.error ? (
                <div className="rounded-[10px] border border-[#FECDD3] bg-[#FFF1F2] px-3.5 py-2.5 text-xs text-[#9F1239]">
                  {previewQ.error instanceof ApiClientError
                    ? `${previewQ.error.code}: ${previewQ.error.message}`
                    : String(previewQ.error)}
                </div>
              ) : preview && preview.brief.cues.length === 0 ? (
                <div className="rounded-[10px] border border-[#E6E8EE] bg-[#F8F9FB] px-3.5 py-3 text-xs text-[#5C6470]">
                  No active PROPOSED/TESTING hypotheses for this comparability context. Openplanet displays pace delta and racing-line offset cleanly.
                </div>
              ) : (
                <ul className="space-y-2">
                  {(preview?.brief.cues ?? []).map((cue) => (
                    <li
                      key={cue.hypothesis_id}
                      className="rounded-[10px] border border-[#E6E8EE] bg-white px-3 py-2.5 text-xs"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold text-[#111827]">
                          #{cue.priority} {cue.segment_id}
                        </span>
                        <span className="font-mono text-[11px] text-[#4B5CE7]">
                          {cue.cue_start_m.toFixed(0)}→{cue.s_end_m.toFixed(0)} m · +
                          {cue.expected_gain_ms_low.toFixed(0)}–{cue.expected_gain_ms_high.toFixed(0)} ms
                        </span>
                      </div>
                      <div className="mt-1 text-[#374151]">{cue.short_drill}</div>
                      <div className="mt-1 flex flex-wrap gap-1.5 font-mono text-[10px] text-[#5C6470]">
                        {cue.predicates.map((p) => (
                          <span
                            key={p.metric_key}
                            className="rounded bg-[#F8F9FB] px-1.5 py-0.5 ring-1 ring-[#E6E8EE]"
                          >
                            {p.metric_key} {p.operator} {p.target_low} {p.unit}
                            {!p.live_supported ? " (offline)" : ""}
                          </span>
                        ))}
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>

          {/* Right Column: Live In-Game HUD Preview & Timeline Scrubber */}
          <div className="flex min-w-0 flex-col justify-between gap-3 rounded-[10px] border border-[#E6E8EE] bg-[#F8F9FB] p-3.5">
            <div className="min-w-0">
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-[11px] font-semibold uppercase tracking-wider text-[#5C6470]">
                <span>Simulated Openplanet HUD</span>
                {frame && (
                  <span className="font-mono text-[#374151]">
                    t = {frame.t_ms} ms · respawns: {frame.respawn_resets}
                  </span>
                )}
              </div>

              {/* Compact Dark Floating HUD Widget mirroring plugins/openplanet_vektor/overlay.as */}
              <div
                data-testid="overlay-hud-widget"
                className="min-w-0 rounded-[10px] border border-[#4B5CE7]/60 bg-[#0F1420] p-3.5 text-[#F9FAFB] shadow-md"
              >
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <div className="flex min-w-0 items-center gap-2">
                    <span
                      className={`shrink-0 rounded px-1.5 py-0.5 font-mono text-[10px] font-bold uppercase ${
                        frame?.mode === "prestart"
                          ? "bg-[#F59E0B]/20 text-[#FCD34D]"
                          : frame?.mode === "finished"
                            ? "bg-[#6B7280]/30 text-[#D1D5DB]"
                            : "bg-[#4B5CE7]/25 text-[#93C5FD]"
                      }`}
                    >
                      {frame?.mode ?? "idle"}
                    </span>
                    <span className="truncate font-medium text-white">
                      {preview?.brief.map_name ?? activeRun.map_name ?? activeRun.map_or_seed}
                    </span>
                  </div>
                  <span className="shrink-0 font-mono text-[11px] text-[#9CA3AF]">
                    {frame?.current_segment_id ?? "--"} · {(frame?.s_m ?? 0).toFixed(0)} m
                  </span>
                </div>

                <div className="mt-3 grid grid-cols-3 gap-2 font-mono">
                  <div className="min-w-0 rounded bg-white/5 px-2 py-1.5">
                    <div className="truncate text-[10px] uppercase text-[#9CA3AF]">Pace Δt</div>
                    <div className={`whitespace-nowrap text-xs font-semibold tabular-nums ${deltaT.cls}`}>
                      {deltaT.text}
                    </div>
                  </div>
                  <div className="min-w-0 rounded bg-white/5 px-2 py-1.5">
                    <div className="truncate text-[10px] uppercase text-[#9CA3AF]">Speed Δv</div>
                    <div className={`whitespace-nowrap text-xs font-semibold tabular-nums ${deltaV.cls}`}>
                      {deltaV.text}
                    </div>
                  </div>
                  <div className="min-w-0 rounded bg-white/5 px-2 py-1.5">
                    <div className="truncate text-[10px] uppercase text-[#9CA3AF]">Speed</div>
                    <div className="whitespace-nowrap text-xs font-semibold tabular-nums text-white">
                      {(frame?.speed_kmh ?? 0).toFixed(1)} km/h
                    </div>
                  </div>
                </div>

                {/* Lateral Line Offset Gauge */}
                <div className="mt-3">
                  <div className="flex justify-between font-mono text-[10px] text-[#9CA3AF]">
                    <span>Line offset vs {preview?.brief.matched_line_id ?? "ref"}</span>
                    <span>
                      {frame?.lateral_offset_vs_line_m !== null &&
                      frame?.lateral_offset_vs_line_m !== undefined
                        ? `${frame.lateral_offset_vs_line_m >= 0 ? "+" : ""}${frame.lateral_offset_vs_line_m.toFixed(2)} m`
                        : "--"}
                    </span>
                  </div>
                  <div className="relative mt-1 h-2 w-full overflow-hidden rounded-full bg-white/10">
                    <div className="absolute left-1/2 top-0 h-full w-px bg-white/40" />
                    <div
                      className="absolute top-0 h-full w-2 -translate-x-1/2 rounded-full bg-[#60A5FA]"
                      style={{ left: `${latBarPct}%` }}
                    />
                  </div>
                </div>

                {/* Active Lookahead Cue Banner */}
                {frame?.active_cue && (
                  <div
                    data-testid="hud-active-cue"
                    className="mt-3 rounded-lg border border-[#4B5CE7]/50 bg-[#4B5CE7]/15 px-3 py-2 text-xs"
                  >
                    <div className="flex items-center justify-between gap-2 font-mono text-[10px] text-[#93C5FD]">
                      <span className="flex items-center gap-1 font-semibold uppercase">
                        <Sparkles className="h-3 w-3" aria-hidden="true" />
                        Cue · {frame.active_cue.segment_id}
                      </span>
                      <span>
                        {frame.active_cue.cue_start_m.toFixed(0)}–{frame.active_cue.s_end_m.toFixed(0)} m
                      </span>
                    </div>
                    <div className="mt-1 font-medium text-white">{frame.active_cue.short_drill}</div>
                  </div>
                )}

                {/* Ephemeral 2.5s Informational Feedback Flash */}
                {frame?.flash && (
                  <div
                    data-testid="hud-flash-banner"
                    className={`mt-3 rounded-lg border px-3 py-2 text-xs break-words ${
                      frame.flash.verdict === "passed"
                        ? "border-[#10B981]/60 bg-[#10B981]/15 text-[#A7F3D0]"
                        : frame.flash.verdict === "missed"
                          ? "border-[#F43F5E]/60 bg-[#F43F5E]/15 text-[#FECDD3]"
                          : "border-[#9CA3AF]/50 bg-white/10 text-[#E5E7EB]"
                    }`}
                  >
                    <div className="flex flex-wrap items-center gap-1.5 font-mono text-[11px] font-bold uppercase">
                      <Flag className="h-3 w-3 shrink-0" aria-hidden="true" />
                      <span>[{frame.flash.verdict}]</span>
                      <span>{frame.flash.headline}</span>
                    </div>
                    <div className="mt-0.5 text-[11px] opacity-90">{frame.flash.detail}</div>
                  </div>
                )}
              </div>
            </div>

            {/* Scrubber & Quick-Jump Playback Bar */}
            {frames.length > 0 && (
              <div className="space-y-2 border-t border-[#E6E8EE] pt-3">
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setPlaying((p) => !p)}
                    aria-label={playing ? "Pause HUD replay" : "Play HUD replay"}
                    className="vk-btn inline-flex h-8 items-center gap-1 rounded-lg bg-[#111827] px-2.5 text-xs font-medium text-white hover:bg-[#1F2937]"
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
                    className="flex-1 accent-[#4B5CE7]"
                  />
                  <span className="font-mono text-[11px] text-[#4B5563] tabular-nums">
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
                    className="vk-btn inline-flex items-center gap-1 rounded-full border border-[#E6E8EE] bg-white px-2.5 py-1 text-[11px] font-medium text-[#374151] hover:bg-[#F2F4F7]"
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
                      className="vk-btn rounded-full border border-[#C7D2FE] bg-[#EEF2FF] px-2.5 py-1 text-[11px] font-medium text-[#3730A3] hover:bg-[#E0E7FF]"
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
                      className="vk-btn rounded-full border border-[#A7F3D0] bg-[#ECFDF5] px-2.5 py-1 text-[11px] font-medium text-[#065F46] hover:bg-[#D1FAE5]"
                    >
                      Jump to Flash
                    </button>
                  )}
                </div>
              </div>
            )}

            <p className="text-[11px] text-[#5C6470]">
              Informational offline mirror preview — Openplanet cues never verify or mutate M1 hypotheses.
            </p>
          </div>
        </div>
      )}
    </section>
  );
}
