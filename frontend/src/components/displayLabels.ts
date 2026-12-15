import type { RunSummaryDTO } from "../types/vektor";
import { segmentLabel } from "./segmentLabel";

export function readableText(text: string): string {
  return text.replace(/\bseg_\d+_[a-z]+(?:_[a-z]+)*\b/g, segmentLabel);
}

/** Presentation labels only. Stored identifiers remain available for API calls and details. */
export function mapLabel(name: string | null | undefined, uid: string): string {
  const clean = name?.replace(/\$[0-9a-f]{3}|\$[a-z<>]/gi, "").trim();
  if (clean && clean !== uid && clean !== "Trackmania map") return clean;
  if (!uid) return "Trackmania map";
  let code = 2166136261;
  for (let index = 0; index < uid.length; index++) {
    code = Math.imul(code ^ uid.charCodeAt(index), 16777619) >>> 0;
  }
  return `Unnamed track · ${code.toString(16).toUpperCase().padStart(8, "0")}`;
}

export function playerLabel(id: string): string {
  return id === "local_player" ? "You" : id.replace(/_/g, " ");
}

export function rulesetLabel(id: string): string {
  return id === "standard_no_tas" ? "Standard" : id.replace(/_/g, " ");
}

export function referenceLabel(id: string): string {
  const suffix = /^line_(\d+|[a-z])$/i.exec(id)?.[1];
  if (!suffix) return "Reference line";
  return `Reference line ${/^\d+$/.test(suffix) ? Number(suffix) : suffix.toUpperCase()}`;
}

export function lapLabel(run: RunSummaryDTO, peers: RunSummaryDTO[] = []): string {
  const date = new Date(run.created_at);
  const recorded = Number.isNaN(date.getTime()) ? "Recording time unavailable" : date.toLocaleString(undefined, {
    month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit",
  });
  const sameLabel = peers.filter((item) => item.created_at === run.created_at && item.total_time_ms === run.total_time_ms)
    .sort((a, b) => a.run_id.localeCompare(b.run_id));
  const suffix = sameLabel.length > 1 ? ` · Lap ${sameLabel.findIndex((item) => item.run_id === run.run_id) + 1}` : "";
  return `${(run.total_time_ms / 1000).toFixed(3)} s${run.completed ? "" : " · unfinished"} · ${recorded}${suffix}`;
}
