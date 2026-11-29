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

  return (
    <section
      id="narrator-config-panel"
      aria-label="Local LLM Coaching Narrator Configuration"
      className="vk-card p-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#E6E8EE] pb-3.5">
        <div className="flex items-center gap-2">
          <Sparkles className="h-4 w-4 text-[#4B5CE7]" aria-hidden="true" />
          <div>
            <h2 className="text-[15px] font-semibold tracking-[-0.01em] text-[#111827]">
              Local LLM Coaching Narrator (M3)
            </h2>
            <p className="mt-0.5 text-xs text-[#5C6470]">
              {status.detail} · Queue: {status.queued_count} queued / {status.running_count} running
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={onRefresh}
            className="vk-btn inline-flex min-h-[30px] items-center gap-1 rounded-full border border-[#E6E8EE] bg-[#F8F9FB] px-3 py-1 text-xs font-medium text-[#374151] hover:bg-[#ECEEF2]"
          >
            <RefreshCw className="h-3 w-3" aria-hidden="true" />
            Refresh Probe
          </button>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close narrator configuration"
            className="vk-btn flex h-8 w-8 items-center justify-center rounded-lg text-[#4B5563] hover:bg-[#F4F5F7]"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
      </div>

      {formError && (
        <div
          role="alert"
          className="mt-3 rounded-lg border border-[#FECDD3] bg-[#FFF1F2] px-3 py-2 text-xs text-[#9F1239]"
        >
          {formError}
        </div>
      )}

      <form onSubmit={handleSubmit} className="mt-4 grid grid-cols-1 gap-3.5 sm:grid-cols-12">
        <div className="sm:col-span-5">
          <label
            htmlFor="narrator-base-url"
            className="block text-[11px] font-medium text-[#374151]"
          >
            Narrator Endpoint URL
          </label>
          <input
            id="narrator-base-url"
            type="url"
            value={baseUrl}
            onChange={(e) => setBaseUrl(e.target.value)}
            placeholder="http://127.0.0.1:11434/v1"
            className="mt-1 w-full rounded-lg border border-[#D5D9E2] bg-white px-3 py-1.5 font-mono text-xs text-[#111827] focus:border-[#4B5CE7]"
          />
        </div>

        <div className="sm:col-span-4">
          <label
            htmlFor="narrator-model-select"
            className="block text-[11px] font-medium text-[#374151]"
          >
            Local Model
          </label>
          {status.available_models.length > 0 ? (
            <select
              id="narrator-model-select"
              value={modelId}
              onChange={(e) => setModelId(e.target.value)}
              className="mt-1 w-full rounded-lg border border-[#D5D9E2] bg-white px-3 py-1.5 font-mono text-xs text-[#111827] focus:border-[#4B5CE7]"
            >
              <option value="">-- Select discovered model --</option>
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
              className="mt-1 w-full rounded-lg border border-[#D5D9E2] bg-white px-3 py-1.5 font-mono text-xs text-[#111827] focus:border-[#4B5CE7]"
            />
          )}
        </div>

        <div className="flex items-end sm:col-span-3">
          <button
            type="submit"
            disabled={updateMut.isPending}
            className="vk-btn inline-flex min-h-[34px] w-full items-center justify-center rounded-full bg-[#4B5CE7] px-4 py-1.5 text-xs font-medium text-white hover:bg-[#3F4FD6] disabled:opacity-55"
          >
            {updateMut.isPending ? "Saving…" : "Save Narrator Config"}
          </button>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 sm:col-span-12">
          <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-[#4B5563]">
            <input
              type="checkbox"
              checked={allowRemote}
              onChange={(e) => setAllowRemote(e.target.checked)}
              className="h-3.5 w-3.5 rounded border-[#D1D5DB] text-[#4B5CE7]"
            />
            <span>Allow non-loopback endpoint (explicit privacy override)</span>
          </label>
          <span className="inline-flex items-center gap-1 text-[11px] text-[#5C6470]">
            <ShieldCheck className="h-3.5 w-3.5 text-[#15803D]" aria-hidden="true" />
            Analytical math frozen; LLM output verified deterministically
          </span>
        </div>
      </form>
    </section>
  );
}
