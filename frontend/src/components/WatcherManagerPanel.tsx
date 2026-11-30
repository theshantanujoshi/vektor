import { useState } from "react";
import {
  FolderPlus,
  Pause,
  Play,
  RefreshCw,
  RotateCcw,
  Trash2,
  X,
} from "lucide-react";
import { ApiClientError } from "../api/client";
import {
  useAddWatchSourceMutation,
  useDeleteWatchSourceMutation,
  usePauseWatcherMutation,
  useRescanWatcherMutation,
  useResumeWatcherMutation,
  useRetryReceiptsMutation,
  useUpdateWatchSourceMutation,
} from "../api/queries";
import type {
  IngestReceiptDTO,
  WatcherStatusDTO,
  WatchRole,
} from "../types/vektor";

interface WatcherManagerPanelProps {
  status: WatcherStatusDTO;
  onSelectRun: (runId: string) => void;
  onClose: () => void;
}

const RECEIPT_BADGE: Record<IngestReceiptDTO["status"], { label: string; cls: string }> = {
  ingested: { label: "Ingested", cls: "vk-chip-success" },
  duplicate: { label: "Duplicate", cls: "vk-chip-accent" },
  pending_settle: { label: "Settling", cls: "vk-chip-warning" },
  ignored: { label: "Ignored", cls: "vk-chip-neutral" },
  failed: { label: "Failed", cls: "vk-chip-danger" },
};

function modeSummaryLabel(status: WatcherStatusDTO): string {
  if (status.mode === "embedded") {
    return status.state === "paused"
      ? `Embedded · paused · PID ${status.owner_pid ?? "?"}`
      : `Embedded · active · PID ${status.owner_pid ?? "?"}`;
  }
  if (status.mode === "external") {
    return `External CLI · ${status.state} · PID ${status.owner_pid ?? "?"}`;
  }
  return "Disabled (--no-watch)";
}

export function WatcherManagerPanel({
  status,
  onSelectRun,
  onClose,
}: WatcherManagerPanelProps) {
  const [rootPath, setRootPath] = useState("");
  const [label, setLabel] = useState("");
  const [role, setRole] = useState<WatchRole>("auto");
  const [autoAnalyze, setAutoAnalyze] = useState(false);
  const [recursive, setRecursive] = useState(true);
  const [actionError, setActionError] = useState<string | null>(null);

  const addMut = useAddWatchSourceMutation();
  const updateMut = useUpdateWatchSourceMutation();
  const deleteMut = useDeleteWatchSourceMutation();
  const pauseMut = usePauseWatcherMutation();
  const resumeMut = useResumeWatcherMutation();
  const rescanMut = useRescanWatcherMutation();
  const retryMut = useRetryReceiptsMutation();

  const reportErr = (err: unknown) => {
    setActionError(err instanceof ApiClientError ? `${err.code}: ${err.message}` : String(err));
  };

  const handleAddSource = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = rootPath.trim();
    if (!trimmed) return;
    setActionError(null);
    try {
      await addMut.mutateAsync({
        root_path: trimmed,
        label: label.trim() || undefined,
        role,
        recursive,
        auto_analyze: autoAnalyze,
        scan_existing: true,
      });
      setRootPath("");
      setLabel("");
    } catch (err) {
      reportErr(err);
    }
  };

  const handleEnableOpenplanet = async () => {
    setActionError(null);
    try {
      await addMut.mutateAsync({
        root_path: status.openplanet_default_dir,
        label: "Openplanet Captures",
        role: "auto",
        recursive: true,
        auto_analyze: false,
        scan_existing: true,
      });
    } catch (err) {
      reportErr(err);
    }
  };

  const failedCount = (status.counts_by_status.failed ?? 0) + (status.counts_by_status.ignored ?? 0);
  const embeddedActive = status.mode === "embedded";

  return (
    <section
      id="watcher-manager-panel"
      aria-label="Folder watcher sources and ingestion queue"
      className="vk-card space-y-5 p-5"
    >
      <div className="vk-card-header items-center">
        <div className="min-w-0">
          <span className="vk-eyebrow">Ingestion</span>
          <h2 className="vk-card-title mt-1">Watch sources &amp; live ingestion</h2>
          <p className="vk-card-subtitle max-w-2xl">
            Readiness-gated auto-ingest via <span className="font-mono">vektor.watcher</span> with
            SHA-256 receipts. Hypotheses always remain manually verified.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <span className="vk-chip vk-chip-neutral font-mono font-medium">
            {modeSummaryLabel(status)}
          </span>
          {embeddedActive && (
            <>
              {status.state === "paused" ? (
                <button
                  type="button"
                  disabled={resumeMut.isPending}
                  onClick={async () => {
                    setActionError(null);
                    try {
                      await resumeMut.mutateAsync();
                    } catch (err) {
                      reportErr(err);
                    }
                  }}
                  className="vk-btn vk-btn-primary vk-btn-sm"
                >
                  <Play className="h-3.5 w-3.5" aria-hidden="true" />
                  Resume
                </button>
              ) : (
                <button
                  type="button"
                  disabled={pauseMut.isPending}
                  onClick={async () => {
                    setActionError(null);
                    try {
                      await pauseMut.mutateAsync();
                    } catch (err) {
                      reportErr(err);
                    }
                  }}
                  className="vk-btn vk-btn-secondary vk-btn-sm"
                >
                  <Pause className="h-3.5 w-3.5" aria-hidden="true" />
                  Pause
                </button>
              )}

              <button
                type="button"
                disabled={rescanMut.isPending}
                onClick={async () => {
                  setActionError(null);
                  try {
                    await rescanMut.mutateAsync();
                  } catch (err) {
                    reportErr(err);
                  }
                }}
                className="vk-btn vk-btn-secondary vk-btn-sm"
              >
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                Rescan now
              </button>
            </>
          )}

          {failedCount > 0 && (
            <button
              type="button"
              disabled={retryMut.isPending}
              onClick={async () => {
                setActionError(null);
                try {
                  await retryMut.mutateAsync(undefined);
                } catch (err) {
                  reportErr(err);
                }
              }}
              className="vk-btn vk-btn-primary vk-btn-sm"
            >
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
              Retry failed ({failedCount})
            </button>
          )}

          <button
            type="button"
            onClick={onClose}
            aria-label="Close watcher manager"
            className="vk-icon-btn h-8 w-8"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
      </div>

      {status.mode === "external" && (
        <div className="vk-alert vk-alert-info">
          <span>
            Watcher lock is owned externally by{" "}
            <span className="font-mono font-medium">vektor watch</span> (PID {status.owner_pid}).
            Source edits and retries sync through{" "}
            <span className="font-mono">watcher.db</span>.
          </span>
        </div>
      )}

      {status.openplanet_default_exists && !status.openplanet_default_registered && (
        <div className="vk-alert vk-alert-info flex-wrap items-center justify-between">
          <span>
            Detected local Openplanet folder at{" "}
            <span className="font-mono">{status.openplanet_default_dir}</span>
          </span>
          <button
            type="button"
            onClick={handleEnableOpenplanet}
            disabled={addMut.isPending}
            className="vk-btn vk-btn-primary vk-btn-sm"
          >
            Watch Openplanet folder
          </button>
        </div>
      )}

      {actionError && (
        <div role="alert" className="vk-alert vk-alert-danger">
          {actionError}
        </div>
      )}

      <div className="space-y-3">
        <h3 className="vk-eyebrow">Watched directories · {status.sources.length}</h3>

        {status.sources.length === 0 ? (
          <p className="rounded-[var(--radius-control)] border border-dashed border-[var(--border-strong)] bg-[var(--bg-well)] px-3.5 py-5 text-center text-[11px] leading-relaxed text-[var(--text-secondary)]">
            No folders registered yet. Add a folder below or start{" "}
            <span className="font-mono">vektor watch --watch-dir ...</span>.
          </p>
        ) : (
          <div className="divide-y divide-[var(--border-subtle)] border-y border-[var(--border-subtle)]">
            {status.sources.map((src) => (
              <div
                key={src.source_id}
                className="flex flex-wrap items-center justify-between gap-3 py-2.5"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-[11.5px] font-medium text-[var(--text-primary)]">
                      {src.label}
                    </span>
                    {!src.exists_on_disk && (
                      <span className="vk-chip vk-chip-danger">Missing on disk</span>
                    )}
                  </div>
                  <div
                    className="truncate font-mono text-[10px] text-[var(--text-muted)]"
                    title={src.root_path}
                  >
                    {src.root_path}
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-3">
                  <label className="flex items-center gap-1.5">
                    <span className="text-[10px] font-medium text-[var(--text-muted)]">Role</span>
                    <select
                      aria-label={`Role for ${src.label}`}
                      value={src.role}
                      onChange={async (e) => {
                        setActionError(null);
                        try {
                          await updateMut.mutateAsync({
                            sourceId: src.source_id,
                            payload: { role: e.target.value as WatchRole },
                          });
                        } catch (err) {
                          reportErr(err);
                        }
                      }}
                      className="vk-select h-7 min-h-0 w-[92px] px-1.5 text-[10.5px]"
                    >
                      <option value="auto">auto</option>
                      <option value="player">player</option>
                      <option value="reference">reference</option>
                    </select>
                  </label>

                  <label className="flex cursor-pointer items-center gap-1.5 text-[10.5px] text-[var(--text-secondary)]">
                    <input
                      type="checkbox"
                      checked={src.auto_analyze}
                      onChange={async (e) => {
                        setActionError(null);
                        try {
                          await updateMut.mutateAsync({
                            sourceId: src.source_id,
                            payload: { auto_analyze: e.target.checked },
                          });
                        } catch (err) {
                          reportErr(err);
                        }
                      }}
                      className="vk-checkbox"
                    />
                    Auto-analyze
                  </label>

                  <label className="flex cursor-pointer items-center gap-1.5 text-[10.5px] text-[var(--text-secondary)]">
                    <input
                      type="checkbox"
                      checked={src.enabled}
                      onChange={async (e) => {
                        setActionError(null);
                        try {
                          await updateMut.mutateAsync({
                            sourceId: src.source_id,
                            payload: { enabled: e.target.checked },
                          });
                        } catch (err) {
                          reportErr(err);
                        }
                      }}
                      className="vk-checkbox"
                    />
                    Enabled
                  </label>

                  <button
                    type="button"
                    aria-label={`Remove source ${src.label}`}
                    onClick={async () => {
                      setActionError(null);
                      try {
                        await deleteMut.mutateAsync(src.source_id);
                      } catch (err) {
                        reportErr(err);
                      }
                    }}
                    className="vk-btn flex h-7 w-7 items-center justify-center rounded-[var(--radius-control)] text-[var(--text-muted)] hover:bg-[var(--danger-bg)] hover:text-[var(--danger)]"
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}

        <form onSubmit={handleAddSource} className="grid grid-cols-1 gap-2 sm:grid-cols-12">
          <input
            aria-label="Watch directory path"
            value={rootPath}
            onChange={(e) => setRootPath(e.target.value)}
            placeholder="Directory path (e.g. D:\telemetry\inbox)…"
            className="vk-input h-8 min-h-0 font-mono text-[11px] sm:col-span-5"
          />
          <input
            aria-label="Source label"
            value={label}
            onChange={(e) => setLabel(e.target.value)}
            placeholder="Label (optional)"
            className="vk-input h-8 min-h-0 text-[11px] sm:col-span-2"
          />
          <select
            aria-label="New source role"
            value={role}
            onChange={(e) => setRole(e.target.value as WatchRole)}
            className="vk-select h-8 min-h-0 text-[11px] sm:col-span-2"
          >
            <option value="auto">Role: auto</option>
            <option value="player">Role: player</option>
            <option value="reference">Role: reference</option>
          </select>
          <div className="flex flex-wrap items-center justify-between gap-2 sm:col-span-3">
            <label className="flex cursor-pointer items-center gap-1.5 text-[10.5px] text-[var(--text-secondary)]">
              <input
                type="checkbox"
                checked={autoAnalyze}
                onChange={(e) => setAutoAnalyze(e.target.checked)}
                className="vk-checkbox"
              />
              Auto-analyze
            </label>
            <label className="flex cursor-pointer items-center gap-1.5 text-[10.5px] text-[var(--text-secondary)]">
              <input
                type="checkbox"
                checked={recursive}
                onChange={(e) => setRecursive(e.target.checked)}
                className="vk-checkbox"
              />
              Recursive
            </label>
            <button
              type="submit"
              disabled={!rootPath.trim() || addMut.isPending}
              className="vk-btn vk-btn-primary vk-btn-sm"
            >
              <FolderPlus className="h-3.5 w-3.5" aria-hidden="true" />
              Add folder
            </button>
          </div>
        </form>
      </div>

      <div className="space-y-2.5 border-t border-[var(--border-subtle)] pt-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="vk-eyebrow">Ingestion receipts</h3>
          <div className="flex flex-wrap items-center gap-2 font-mono text-[10px] tabular-nums text-[var(--text-muted)]">
            <span>ingested {status.counts_by_status.ingested ?? 0}</span>
            <span className="text-[var(--text-faint)]">·</span>
            <span>duplicate {status.counts_by_status.duplicate ?? 0}</span>
            <span className="text-[var(--text-faint)]">·</span>
            <span>ignored {status.counts_by_status.ignored ?? 0}</span>
            <span className="text-[var(--text-faint)]">·</span>
            <span className={failedCount > 0 ? "text-[var(--danger)]" : ""}>
              failed {status.counts_by_status.failed ?? 0}
            </span>
            <span className="text-[var(--text-faint)]">·</span>
            <span>pending {status.active_pending_count}</span>
          </div>
        </div>

        {status.recent_receipts.length === 0 ? (
          <p className="py-2 text-[11px] text-[var(--text-muted)]">No files processed yet.</p>
        ) : (
          <div className="max-h-64 divide-y divide-[var(--border-subtle)] overflow-y-auto border-y border-[var(--border-subtle)]">
            {status.recent_receipts.map((rec) => {
              const badge = RECEIPT_BADGE[rec.status];
              return (
                <div
                  key={rec.source_path}
                  className="flex flex-wrap items-center justify-between gap-2 py-2"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className={`vk-chip ${badge.cls}`}>{badge.label}</span>
                      <span
                        className="truncate font-mono text-[11px] font-medium text-[var(--text-primary)]"
                        title={rec.source_path}
                      >
                        {rec.filename}
                      </span>
                      {rec.run_id && (
                        <button
                          type="button"
                          onClick={() => onSelectRun(rec.run_id!)}
                          className="font-mono text-[10px] font-medium text-[var(--accent)] hover:underline"
                        >
                          {rec.run_id}
                        </button>
                      )}
                      {rec.analysis_status !== "not_requested" && (
                        <span className="rounded-[4px] bg-[var(--bg-subtle)] px-1.5 py-0.5 font-mono text-[9.5px] text-[var(--text-secondary)]">
                          analysis: {rec.analysis_status}
                        </span>
                      )}
                      {rec.source_missing && (
                        <span className="rounded-[4px] bg-[var(--bg-subtle)] px-1.5 py-0.5 text-[9.5px] text-[var(--text-muted)]">
                          source removed · run kept
                        </span>
                      )}
                    </div>
                    {rec.last_error && (
                      <div
                        className="mt-1 truncate text-[10px] text-[var(--danger)]"
                        title={rec.last_error}
                      >
                        {rec.last_error}
                      </div>
                    )}
                  </div>

                  {(rec.status === "failed" || rec.status === "ignored") && (
                    <button
                      type="button"
                      disabled={retryMut.isPending}
                      onClick={async () => {
                        setActionError(null);
                        try {
                          await retryMut.mutateAsync([rec.source_path]);
                        } catch (err) {
                          reportErr(err);
                        }
                      }}
                      className="vk-btn vk-btn-secondary vk-btn-xs"
                    >
                      <RotateCcw className="h-3 w-3" aria-hidden="true" />
                      Retry
                    </button>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </section>
  );
}
