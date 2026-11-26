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
  ingested: {
    label: "Ingested",
    cls: "bg-[#ECFDF5] text-[#065F46] border-[#A7F3D0]",
  },
  duplicate: {
    label: "Duplicate",
    cls: "bg-[#EEF2FF] text-[#3730A3] border-[#C7D2FE]",
  },
  pending_settle: {
    label: "Settling",
    cls: "bg-[#FFFBEB] text-[#92400E] border-[#FDE68A]",
  },
  ignored: {
    label: "Ignored",
    cls: "bg-[#F3F4F6] text-[#374151] border-[#D1D5DB]",
  },
  failed: {
    label: "Failed",
    cls: "bg-[#FFF1F2] text-[#9F1239] border-[#FECDD3]",
  },
};

function modeSummaryLabel(status: WatcherStatusDTO): string {
  if (status.mode === "embedded") {
    return status.state === "paused"
      ? `Embedded (Paused • PID ${status.owner_pid ?? "?"})`
      : `Embedded (Active • PID ${status.owner_pid ?? "?"})`;
  }
  if (status.mode === "external") {
    return `External CLI (${status.state} • PID ${status.owner_pid ?? "?"})`;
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
      className="vk-card p-5 space-y-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#E6E8EE] pb-3.5">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-sm font-semibold text-[#111827]">
              Watch Sources &amp; Live Ingestion
            </h2>
            <span className="rounded-full border border-[#E6E8EE] bg-[#F8F9FB] px-2.5 py-0.5 font-mono text-[11px] font-medium text-[#374151]">
              {modeSummaryLabel(status)}
            </span>
          </div>
          <p className="mt-1 text-xs text-[#4B5563]">
            Readiness-gated auto-ingest via <span className="font-mono">vektor.watcher</span> with
            SHA-256 receipts. Hypotheses always remain manually verified.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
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
                  className="vk-btn inline-flex min-h-[34px] items-center gap-1.5 rounded-full bg-[#065F46] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#047857]"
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
                  className="vk-btn inline-flex min-h-[34px] items-center gap-1.5 rounded-full border border-[#E6E8EE] bg-[#F8F9FB] px-3 py-1.5 text-xs font-medium text-[#111827] hover:bg-[#F2F4F7]"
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
                className="vk-btn inline-flex min-h-[34px] items-center gap-1.5 rounded-full border border-[#E6E8EE] bg-[#F8F9FB] px-3 py-1.5 text-xs font-medium text-[#111827] hover:bg-[#F2F4F7]"
              >
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                Rescan Now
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
              className="vk-btn inline-flex min-h-[34px] items-center gap-1.5 rounded-full bg-[#111827] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#1F2937]"
            >
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
              Retry Failed ({failedCount})
            </button>
          )}

          <button
            type="button"
            onClick={onClose}
            aria-label="Close watcher manager"
            className="vk-btn flex h-8 w-8 items-center justify-center rounded-lg text-[#4B5563] hover:bg-[#F2F4F7]"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
      </div>

      {status.mode === "external" && (
        <div className="rounded-lg border border-[#E6E8EE] bg-[#F8F9FB] px-3.5 py-2 text-xs text-[#374151]">
          Watcher lock is owned externally by <span className="font-mono font-medium">vektor watch</span>{" "}
          (PID {status.owner_pid}). Source edits and retries sync through <span className="font-mono">watcher.db</span>.
        </div>
      )}

      {status.openplanet_default_exists && !status.openplanet_default_registered && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#C7D2FE] bg-[#EEF2FF] px-3.5 py-2.5 text-xs text-[#312E81]">
          <span>
            Detected local Openplanet folder at{" "}
            <span className="font-mono">{status.openplanet_default_dir}</span>
          </span>
          <button
            type="button"
            onClick={handleEnableOpenplanet}
            disabled={addMut.isPending}
            className="vk-btn rounded-full bg-[#4B5CE7] px-3 py-1 text-xs font-medium text-white hover:bg-[#3F4FD6]"
          >
            Watch Openplanet Folder
          </button>
        </div>
      )}

      {actionError && (
        <div
          role="alert"
          className="rounded-lg border border-[#FECDD3] bg-[#FFF1F2] px-3 py-2 text-xs text-[#9F1239]"
        >
          {actionError}
        </div>
      )}

      {/* Watched Directories List + Add Form */}
      <div className="space-y-3">
        <h3 className="text-xs font-semibold uppercase tracking-wide text-[#5C6470]">
          Watched Directories ({status.sources.length})
        </h3>

        {status.sources.length === 0 ? (
          <p className="text-xs text-[#5C6470]">
            No folders registered yet. Add a folder below or start <span className="font-mono">vektor watch --watch-dir ...</span>.
          </p>
        ) : (
          <div className="divide-y divide-[#E6E8EE] border-y border-[#E6E8EE]">
            {status.sources.map((src) => (
              <div
                key={src.source_id}
                className="flex flex-wrap items-center justify-between gap-3 py-2.5 text-xs"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <span className="font-medium text-[#111827]">{src.label}</span>
                    {!src.exists_on_disk && (
                      <span className="rounded bg-[#FFF1F2] px-1.5 py-0.5 text-[10px] font-medium text-[#9F1239]">
                        Missing on disk
                      </span>
                    )}
                  </div>
                  <div className="truncate font-mono text-[11px] text-[#5C6470]" title={src.root_path}>
                    {src.root_path}
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-3">
                  <label className="flex items-center gap-1.5 text-[#374151]">
                    <span className="text-[11px] text-[#5C6470]">Role</span>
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
                      className="rounded-md border border-[#D5D9E2] bg-white px-2 py-1 text-xs text-[#111827]"
                    >
                      <option value="auto">auto</option>
                      <option value="player">player</option>
                      <option value="reference">reference</option>
                    </select>
                  </label>

                  <label className="flex cursor-pointer items-center gap-1.5 text-[#374151]">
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
                      className="h-3.5 w-3.5 rounded border-[#D5D9E2]"
                    />
                    Auto-analyze
                  </label>

                  <label className="flex cursor-pointer items-center gap-1.5 text-[#374151]">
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
                      className="h-3.5 w-3.5 rounded border-[#D5D9E2]"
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
                    className="vk-btn inline-flex h-8 w-8 items-center justify-center rounded-lg text-[#5C6470] hover:bg-[#FFF1F2] hover:text-[#9F1239]"
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}

        <form onSubmit={handleAddSource} className="grid grid-cols-1 gap-2.5 pt-1 sm:grid-cols-12">
          <input
            aria-label="Watch directory path"
            value={rootPath}
            onChange={(e) => setRootPath(e.target.value)}
            placeholder="Directory path (e.g. D:\telemetry\inbox)…"
            className="sm:col-span-5 rounded-lg border border-[#D5D9E2] bg-white px-2.5 py-1.5 font-mono text-xs text-[#111827]"
          />
          <input
            aria-label="Source label"
            value={label}
            onChange={(e) => setLabel(e.target.value)}
            placeholder="Label (optional)"
            className="sm:col-span-2 rounded-lg border border-[#D5D9E2] bg-white px-2.5 py-1.5 text-xs text-[#111827]"
          />
          <select
            aria-label="New source role"
            value={role}
            onChange={(e) => setRole(e.target.value as WatchRole)}
            className="sm:col-span-2 rounded-lg border border-[#D5D9E2] bg-white px-2.5 py-1.5 text-xs text-[#111827]"
          >
            <option value="auto">Role: auto</option>
            <option value="player">Role: player</option>
            <option value="reference">Role: reference</option>
          </select>
          <div className="sm:col-span-3 flex flex-wrap items-center justify-between gap-2">
            <label className="flex cursor-pointer items-center gap-1.5 text-xs text-[#374151]">
              <input
                type="checkbox"
                checked={autoAnalyze}
                onChange={(e) => setAutoAnalyze(e.target.checked)}
                className="h-3.5 w-3.5 rounded border-[#D5D9E2]"
              />
              Auto-analyze
            </label>
            <label className="flex cursor-pointer items-center gap-1.5 text-xs text-[#374151]">
              <input
                type="checkbox"
                checked={recursive}
                onChange={(e) => setRecursive(e.target.checked)}
                className="h-3.5 w-3.5 rounded border-[#D5D9E2]"
              />
              Recursive
            </label>
            <button
              type="submit"
              disabled={!rootPath.trim() || addMut.isPending}
              className="vk-btn inline-flex min-h-[34px] items-center gap-1.5 rounded-full bg-[#4B5CE7] px-3.5 py-1.5 text-xs font-medium text-white hover:bg-[#3F4FD6] disabled:opacity-45"
            >
              <FolderPlus className="h-3.5 w-3.5" aria-hidden="true" />
              Add Folder
            </button>
          </div>
        </form>
      </div>

      {/* Receipt Ledger */}
      <div className="space-y-2.5 border-t border-[#E6E8EE] pt-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-xs font-semibold uppercase tracking-wide text-[#5C6470]">
            Ingestion Receipts
          </h3>
          <div className="flex flex-wrap items-center gap-3 font-mono text-[11px] tabular-nums text-[#4B5563]">
            <span>ingested: {status.counts_by_status.ingested ?? 0}</span>
            <span>duplicate: {status.counts_by_status.duplicate ?? 0}</span>
            <span>ignored: {status.counts_by_status.ignored ?? 0}</span>
            <span>failed: {status.counts_by_status.failed ?? 0}</span>
            <span>pending: {status.active_pending_count}</span>
          </div>
        </div>

        {status.recent_receipts.length === 0 ? (
          <p className="text-xs text-[#5C6470]">No files processed yet.</p>
        ) : (
          <div className="max-h-64 divide-y divide-[#E6E8EE] overflow-y-auto border-y border-[#E6E8EE]">
            {status.recent_receipts.map((rec) => {
              const badge = RECEIPT_BADGE[rec.status];
              return (
                <div
                  key={rec.source_path}
                  className="flex flex-wrap items-center justify-between gap-2 py-2 text-xs"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className={`rounded-full border px-2 py-0.5 text-[10px] font-medium ${badge.cls}`}
                      >
                        {badge.label}
                      </span>
                      <span className="truncate font-mono font-medium text-[#111827]" title={rec.source_path}>
                        {rec.filename}
                      </span>
                      {rec.run_id && (
                        <button
                          type="button"
                          onClick={() => onSelectRun(rec.run_id!)}
                          className="font-mono text-[11px] font-medium text-[#4B5CE7] hover:underline"
                        >
                          {rec.run_id}
                        </button>
                      )}
                      {rec.analysis_status !== "not_requested" && (
                        <span className="rounded bg-[#F3F4F6] px-1.5 py-0.5 font-mono text-[10px] text-[#4B5563]">
                          analysis: {rec.analysis_status}
                        </span>
                      )}
                      {rec.source_missing && (
                        <span className="rounded bg-[#F3F4F6] px-1.5 py-0.5 text-[10px] text-[#5C6470]">
                          source removed (run kept)
                        </span>
                      )}
                    </div>
                    {rec.last_error && (
                      <div className="mt-1 truncate text-[11px] text-[#5C6470]" title={rec.last_error}>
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
                      className="vk-btn inline-flex min-h-[28px] items-center gap-1 rounded-full border border-[#D5D9E2] bg-white px-2.5 py-1 text-[11px] font-medium text-[#111827] hover:bg-[#F2F4F7]"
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
