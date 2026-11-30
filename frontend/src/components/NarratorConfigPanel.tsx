import { useEffect, useState, type FormEvent } from "react";
import { RefreshCw, ShieldCheck, Sparkles, X } from "lucide-react";
import { ApiClientError } from "../api/client";
import { useUpdateNarratorConfigMutation } from "../api/queries";
import type { NarratorStatusDTO } from "../types/vektor";

interface NarratorConfigPanelProps {
  status: NarratorStatusDTO;
  onRefresh: () => void;
  onClose: () => void;
}

export function NarratorConfigPanel({ status, onRefresh, onClose }: NarratorConfigPanelProps) {
  const [baseUrl, setBaseUrl] = useState(status.base_url);
  const [modelId, setModelId] = useState(status.model_id ?? "");
  const [allowRemote, setAllowRemote] = useState(status.allow_remote);
  const [formError, setFormError] = useState<string | null>(null);
  const updateMut = useUpdateNarratorConfigMutation();

  useEffect(() => {
    setBaseUrl(status.base_url);
    setModelId(status.model_id ?? "");
    setAllowRemote(status.allow_remote);
  }, [status.base_url, status.model_id, status.allow_remote]);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setFormError(null);
    try {
      await updateMut.mutateAsync({
        base_url: baseUrl.trim(),
        model: modelId.trim() || null,
        allow_remote: allowRemote,
      });
    } catch (err) {
      setFormError(err instanceof ApiClientError ? `${err.code}: ${err.message}` : String(err));
    }
  };

  const statusChip =
    status.status_code === "ready"
      ? { label: "Ready", cls: "vk-chip-success" }
      : status.status_code === "model_not_configured"
        ? { label: "Select model", cls: "vk-chip-warning" }
        : status.status_code === "model_unavailable"
          ? { label: "Model missing", cls: "vk-chip-warning" }
          : { label: "Offline", cls: "vk-chip-neutral" };

  return (
    <section
      id="narrator-config-panel"
      aria-label="Local LLM Coaching Narrator Configuration"
      className="vk-card p-5"
    >
      <div className="vk-card-header">
        <div className="flex items-start gap-2.5">
          <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-[6px] bg-[var(--accent-tint)] text-[var(--accent)]">
            <Sparkles className="h-4 w-4" aria-hidden="true" />
          </span>
          <div>
            <span className="vk-eyebrow">Local Coach</span>
            <h2 className="vk-card-title mt-0.5">Grounded explanation settings</h2>
            <p className="vk-card-subtitle">
              {status.detail} · Queue {status.queued_count} queued / {status.running_count} running
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <span className={`vk-chip ${statusChip.cls}`}>{statusChip.label}</span>
          <button
            type="button"
            onClick={onRefresh}
            className="vk-btn vk-btn-secondary vk-btn-sm"
          >
            <RefreshCw className="h-3 w-3" aria-hidden="true" />
            Refresh probe
          </button>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close narrator configuration"
            className="vk-icon-btn h-8 w-8"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
      </div>

      {formError && (
        <div role="alert" className="vk-alert vk-alert-danger mt-3">
          {formError}
        </div>
      )}

      <form onSubmit={handleSubmit} className="mt-4 grid grid-cols-1 gap-3.5 sm:grid-cols-12">
        <div className="sm:col-span-5">
          <label htmlFor="narrator-base-url" className="vk-label">
            Narrator endpoint URL
          </label>
          <input
            id="narrator-base-url"
            type="url"
            value={baseUrl}
            onChange={(e) => setBaseUrl(e.target.value)}
            placeholder="http://127.0.0.1:11434/v1"
            className="vk-input mt-1.5 font-mono text-[11px]"
          />
        </div>

        <div className="sm:col-span-4">
          <label htmlFor="narrator-model-select" className="vk-label">
            Local model
          </label>
          {status.available_models.length > 0 ? (
            <select
              id="narrator-model-select"
              value={modelId}
              onChange={(e) => setModelId(e.target.value)}
              className="vk-select mt-1.5 font-mono text-[11px]"
            >
              <option value="">Select discovered model</option>
              {status.available_models.map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
              {modelId && !status.available_models.includes(modelId) && (
                <option value={modelId}>{modelId} (custom)</option>
              )}
            </select>
          ) : (
            <input
              id="narrator-model-select"
              type="text"
              value={modelId}
              onChange={(e) => setModelId(e.target.value)}
              placeholder="e.g. qwen2.5:7b-instruct"
              className="vk-input mt-1.5 font-mono text-[11px]"
            />
          )}
        </div>

        <div className="flex items-end sm:col-span-3">
          <button
            type="submit"
            disabled={updateMut.isPending}
            className="vk-btn vk-btn-primary w-full"
          >
            {updateMut.isPending ? "Saving…" : "Save Narrator Config"}
          </button>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-subtle)] pt-3 sm:col-span-12">
          <label className="inline-flex cursor-pointer items-center gap-2 text-[11px] text-[var(--text-secondary)]">
            <input
              type="checkbox"
              checked={allowRemote}
              onChange={(e) => setAllowRemote(e.target.checked)}
              className="vk-checkbox"
            />
            <span>Allow non-loopback endpoint (explicit privacy override)</span>
          </label>
          <span className="inline-flex items-center gap-1 text-[10px] text-[var(--text-muted)]">
            <ShieldCheck className="h-3.5 w-3.5 text-[var(--success)]" aria-hidden="true" />
            Analytical math frozen · LLM output verified deterministically
          </span>
        </div>
      </form>
    </section>
  );
}
