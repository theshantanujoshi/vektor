import { memo, useEffect, useId, useRef, useState } from "react";
import { ApiClientError } from "../../api/client";
import { deleteConversation, fetchConversation, fetchConversations, fetchIntelligenceInsights, fetchIntelligenceStatus, resetIntelligenceModels, retrainIntelligence, sendAssistantMessage } from "../../api/intelligence";
import type { AssistantMessageDTO, AssistantWorkspaceContext, ConversationSummaryDTO, DeepLinkActionDTO, IntelligenceInsightsDTO, IntelligenceStatusDTO } from "../../types/intelligence";
import { mapLabel, playerLabel, readableText } from "../displayLabels";
import { segmentLabel } from "../segmentLabel";
import { AssistantCharts } from "./AssistantCharts";

export interface AssistantPanelProps {
  context: AssistantWorkspaceContext;
  onOpenLap?: (runId: string) => void;
  onFocusSegment?: (segmentId: string) => void;
  onHoverS?: (sM: number | null) => void;
  onNavigateSection?: (section: string) => void;
  onClose?: () => void;
}
const prompts = ["Am I improving or more inconsistent?", "Compare with my baseline", "What has the ML engine learned?"];
const sections = new Set(["overview", "telemetry", "attributions", "hypotheses", "practice", "history"]);
const stateLabels: Record<string, string> = { ready: "Ready", endpoint_offline: "Offline", model_not_configured: "Model not configured", model_unavailable: "Model unavailable", remote_rejected: "Remote endpoint rejected by local-first policy" };
const errorText = (error: unknown) => error instanceof ApiClientError ? `${error.message} (${error.code})` : error instanceof Error ? error.message : "Intelligence request failed. Please retry.";

/** A deliberately small markdown subset: React escapes all text; URLs and HTML stay inert. */
function Narrative({ text }: { text: string }) {
  return <div className="vk-prose max-w-[72ch] space-y-2 whitespace-pre-wrap [overflow-wrap:anywhere]">{text.split(/\n\s*\n/).map((paragraph, i) => <p key={i}>{paragraph.replace(/^#{1,6}\s/gm, "").split(/(`[^`]+`|\*\*[^*]+\*\*)/g).map((part, j) => part.startsWith("`") && part.endsWith("`") ? <code key={j} className="font-mono text-xs">{part.slice(1, -1)}</code> : part.startsWith("**") && part.endsWith("**") ? <strong key={j}>{readableText(part.slice(2, -2))}</strong> : readableText(part))}</p>)}</div>;
}

function actionHandler(action: DeepLinkActionDTO, props: Omit<AssistantPanelProps, "context">): (() => void) | null {
  const validId = (value: unknown): value is string => typeof value === "string" && value.trim().length > 0 && value.length <= 512 && !/[\u0000-\u001f]/.test(value);
  switch (action.action) {
    case "open_lap": return validId(action.run_id) && props.onOpenLap ? () => props.onOpenLap!(action.run_id!) : null;
    case "focus_segment": return validId(action.segment_id) && props.onFocusSegment ? () => props.onFocusSegment!(action.segment_id!) : null;
    case "hover_s": return props.onHoverS && (action.s_m === null || typeof action.s_m === "number" && Number.isFinite(action.s_m) && action.s_m >= 0) ? () => props.onHoverS!(action.s_m ?? null) : null;
    case "open_section": return props.onNavigateSection && typeof action.section === "string" && sections.has(action.section) ? () => props.onNavigateSection!(action.section!) : null;
    default: return null;
  }
}

const MessageList = memo(function MessageList({ messages, ...props }: Omit<AssistantPanelProps, "context"> & { messages: AssistantMessageDTO[] }) {
  return <div className="min-h-[220px] space-y-4" role="log" aria-label="Analyst conversation" aria-live="polite" aria-relevant="additions">
    {messages.map((message) => <article key={message.message_id} className="min-w-0 space-y-2 border-b border-[var(--border-subtle)] pb-4 text-sm [overflow-wrap:anywhere]" aria-label={message.role === "user" ? "Your message" : "Analyst response"}>
      <h3 className="vk-card-title">{message.role === "user" ? "You" : "Analyst"}</h3>
      <Narrative text={message.content} />
      <AssistantCharts charts={message.charts} />
      {message.citations.length > 0 && <ul aria-label="Evidence citations" className="flex flex-wrap gap-2">{message.citations.map((citation, i) => <li key={`${citation.id}-${i}`} className="rounded border border-[var(--border-subtle)] bg-[var(--bg-well)] px-2 py-1 text-xs" title={citation.detail ?? undefined}>{citation.kind}: {citation.kind === "segment" ? segmentLabel(citation.id) : citation.kind === "sql" ? citation.label : readableText(citation.label)}{citation.detail && <span className="block text-[var(--text-secondary)]">{citation.detail}</span>}</li>)}</ul>}
      {message.evidence_type && <p className="text-xs text-[var(--text-secondary)]">Evidence: {message.evidence_type.replace(/_/g, " ")}</p>}
      {message.confidence_note && <p className="text-xs text-[var(--text-secondary)]">{readableText(message.confidence_note)}</p>}
      <div className="flex flex-wrap gap-2">{message.actions.map((action, i) => { const handler = actionHandler(action, props); return <button key={i} type="button" className="vk-btn vk-btn-secondary vk-btn-sm" disabled={!handler} onClick={handler ?? undefined}>{readableText(action.label)}</button>; })}</div>
    </article>)}
  </div>;
});

export function AssistantPanel(props: AssistantPanelProps) {
  const { context, onClose } = props;
  const id = useId();
  const [collapsed, setCollapsed] = useState(false);
  const [tab, setTab] = useState<"chat" | "insights">("chat");
  const [status, setStatus] = useState<IntelligenceStatusDTO | null>(null);
  const [statusError, setStatusError] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [prompt, setPrompt] = useState("");
  const [busy, setBusy] = useState(false);
  const [degraded, setDegraded] = useState(false);
  const [conversations, setConversations] = useState<ConversationSummaryDTO[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [messages, setMessages] = useState<AssistantMessageDTO[]>([]);
  const [insights, setInsights] = useState<IntelligenceInsightsDTO | null>(null);
  const [confirmReset, setConfirmReset] = useState(false);
  const mounted = useRef(false);
  const operation = useRef(false);
  const revision = useRef(0);
  const toggleRef = useRef<HTMLButtonElement>(null);
  const resetRef = useRef<HTMLButtonElement>(null);
  const chatTab = useRef<HTMLButtonElement>(null);
  const insightsTab = useRef<HTMLButtonElement>(null);
  const scope = context.selected_comp_key;

  async function refreshStatus() {
    try { const next = await fetchIntelligenceStatus(); if (mounted.current) { setStatus(next); setStatusError(""); } }
    catch (e) { if (mounted.current) setStatusError(errorText(e)); }
  }
  useEffect(() => {
    mounted.current = true;
    void refreshStatus();
    const timer = window.setInterval(() => { void refreshStatus(); }, 15000);
    return () => { mounted.current = false; revision.current += 1; window.clearInterval(timer); };
  }, []);
  useEffect(() => {
    let active = true;
    setInsights(null);
    void fetchIntelligenceInsights(scope).then((value) => { if (active) setInsights(value); }).catch((e) => { if (active) setError(errorText(e)); });
    return () => { active = false; };
  }, [scope]);
  useEffect(() => {
    void fetchConversations().then((value) => { if (mounted.current) setConversations(value); }).catch((e) => { if (mounted.current) setError(errorText(e)); });
  }, []);

  async function perform(work: () => Promise<void>) {
    if (operation.current) return;
    operation.current = true; setBusy(true); setError(""); setNotice("");
    try { await work(); } catch (e) { if (mounted.current) setError(errorText(e)); }
    finally { operation.current = false; if (mounted.current) setBusy(false); }
  }
  async function submit(text = prompt) {
    if (!text.trim() || operation.current) return;
    const capturedRevision = revision.current;
    await perform(async () => {
      const result = await sendAssistantMessage(text.trim(), context, conversationId);
      if (!mounted.current || revision.current !== capturedRevision) return;
      setMessages((previous) => [...previous, { message_id: `user-${result.message.message_id}`, role: "user", content: text.trim(), created_at: new Date().toISOString(), charts: [], citations: [], actions: [] }, result.message]);
      setConversationId(result.conversation_id); setDegraded(result.degraded || !result.ollama_used); setPrompt("");
      // A history refresh failure must not discard a successful answer.
      try { const list = await fetchConversations(); if (mounted.current) setConversations(list); } catch { /* Refresh remains available. */ }
      void refreshStatus();
    });
  }
  async function selectConversation(value: string) {
    if (!value) { revision.current += 1; setConversationId(null); setMessages([]); setDegraded(false); return; }
    await perform(async () => { const detail = await fetchConversation(value); if (mounted.current) { setConversationId(value); setMessages(detail.messages); setDegraded(false); } });
  }
  async function refreshLearned() {
    const [next, list] = await Promise.all([fetchIntelligenceInsights(scope), fetchConversations()]);
    if (mounted.current) { setInsights(next); setConversations(list); }
    await refreshStatus();
  }
  const progress = status?.readiness_progress;
  const offline = status !== null && status.ollama_status !== "ready";
  function closeReset() { setConfirmReset(false); resetRef.current?.focus(); }
  function collapse() { setCollapsed(true); toggleRef.current?.focus(); }

  return <section className="vk-card min-w-0 p-4 [overflow-wrap:anywhere]" aria-label="Embedded Analyst" onKeyDown={(event) => {
    if (event.key === "Escape") { event.stopPropagation(); if (confirmReset) closeReset(); else if (onClose) onClose(); else if (!collapsed) collapse(); }
  }}>
    <header className="vk-card-header">
      <div><h2 className="vk-card-title">Analyst</h2><p className="vk-card-subtitle">Local evidence, metrics and learned patterns</p></div>
      <div className="flex flex-wrap gap-2"><button type="button" ref={toggleRef} className="vk-btn vk-btn-ghost vk-btn-sm" aria-expanded={!collapsed} aria-controls={`${id}-body`} onClick={() => setCollapsed(!collapsed)}>{collapsed ? "Expand Analyst" : "Collapse Analyst"}</button>{onClose && <button type="button" className="vk-btn vk-btn-ghost vk-btn-sm" onClick={onClose}>Close Analyst</button>}</div>
    </header>
    <div id={`${id}-body`} hidden={collapsed} className="min-w-0 space-y-4 pt-3">
      <div className="space-y-1 text-xs" role="status">
        {status ? <><p>Ollama: {stateLabels[status.ollama_status] ?? status.ollama_status.replace(/_/g, " ")}{status.ollama_model ? ` · ${status.ollama_model}` : ""}</p><p>{status.capture_active ? "Capture-First active: training paused during live capture." : "Capture-First idle: background training may run."} {status.worker_busy ? "Worker busy." : "Worker idle."}</p><p>{status.detail}</p><p className="tabular-nums">{progress?.anomaly_runs_collected} / {progress?.anomaly_runs_required} clean runs collected for segment anomaly baseline</p><p className="tabular-nums">{progress?.supervised_runs_collected} / {progress?.supervised_runs_required} clean runs collected for supervised models</p>{progress && progress.anomaly_runs_collected < progress.anomaly_runs_required && <p>Anomaly scoring unlocks at {progress.anomaly_runs_required} clean runs. Descriptive metrics remain available.</p>}{progress && progress.supervised_runs_collected < progress.supervised_runs_required && <p>Supervised predictions unlock at {progress.supervised_runs_required} clean runs.</p>}<p>{status.indexed_runs} indexed runs · {status.trainable_runs} trainable · {status.active_insights_count} insights · {status.trained_models_count} models</p></> : <p>Loading intelligence status…</p>}
      </div>
      {statusError && <div role="alert" className="vk-alert vk-alert-danger">Status unavailable: {statusError} <button type="button" className="vk-btn vk-btn-secondary vk-btn-sm" onClick={() => void refreshStatus()}>Retry status</button></div>}
      {(offline || degraded) && <p className="vk-alert vk-alert-warning" role="status">Degraded mode — {offline ? stateLabels[status.ollama_status] ?? "Local model unavailable" : "Deterministic response"}. Deterministic metrics, evidence and charts remain available.</p>}
      <div role="tablist" aria-label="Analyst views" className="flex flex-wrap gap-2" onKeyDown={(event) => {
        if (["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) { event.preventDefault(); const next = event.key === "Home" ? "chat" : event.key === "End" ? "insights" : tab === "chat" ? "insights" : "chat"; setTab(next); (next === "chat" ? chatTab : insightsTab).current?.focus(); }
      }}>{(["chat", "insights"] as const).map((value) => <button type="button" key={value} ref={value === "chat" ? chatTab : insightsTab} id={`${id}-${value}-tab`} role="tab" aria-selected={tab === value} aria-controls={`${id}-${value}`} tabIndex={tab === value ? 0 : -1} className={`vk-btn vk-btn-sm ${tab === value ? "vk-btn-accent" : "vk-btn-secondary"}`} onClick={() => setTab(value)}>{value === "chat" ? "Chat" : "Insights"}</button>)}</div>
      {error && <p role="alert" className="vk-alert vk-alert-danger">{error}</p>}{notice && <p role="status" className="vk-alert vk-alert-info">{notice}</p>}
      <div id={`${id}-chat`} role="tabpanel" aria-labelledby={`${id}-chat-tab`} hidden={tab !== "chat"} className="min-w-0 space-y-4">
        <div className="flex min-w-0 flex-wrap items-end gap-2"><label className="min-w-0 flex-1 text-xs" htmlFor={`${id}-history`}>Conversation history<select id={`${id}-history`} className="vk-input w-full min-w-0" disabled={busy} value={conversationId ?? ""} onChange={(e) => void selectConversation(e.target.value)}><option value="">New conversation</option>{conversationId && !conversations.some((c) => c.conversation_id === conversationId) && <option value={conversationId}>Current conversation</option>}{conversations.map((c) => <option key={c.conversation_id} value={c.conversation_id}>{c.title} · {playerLabel(c.player_id)}</option>)}</select></label><button type="button" className="vk-btn vk-btn-secondary vk-btn-sm" disabled={busy || !conversationId} onClick={() => void perform(async () => { const result = await deleteConversation(conversationId!); if (!result.deleted) throw new Error("Conversation could not be deleted."); if (mounted.current) { setConversations((list) => list.filter((c) => c.conversation_id !== conversationId)); setConversationId(null); setMessages([]); setDegraded(false); setNotice("Conversation deleted."); } })}>Delete conversation</button></div>
        {messages.length === 0 && <div className="space-y-2"><p className="text-sm text-[var(--text-secondary)]">Ask about your selected {mapLabel(null, context.selected_comp_key ?? "")} and captured laps.</p><div className="flex flex-wrap gap-2">{prompts.map((text) => <button type="button" key={text} className="vk-btn vk-btn-secondary vk-btn-sm h-auto whitespace-normal text-left" disabled={busy} onClick={() => void submit(text)}>{text}</button>)}</div></div>}
        <MessageList onOpenLap={props.onOpenLap} onFocusSegment={props.onFocusSegment} onHoverS={props.onHoverS} onNavigateSection={props.onNavigateSection} messages={messages} />
        <form className="space-y-2" onSubmit={(e) => { e.preventDefault(); void submit(); }}>
          <label htmlFor={`${id}-prompt`} className="vk-card-title">Ask the Analyst</label><textarea id={`${id}-prompt`} className="vk-input block w-full resize-y" rows={3} maxLength={12000} placeholder="Ask about your driving evidence…" value={prompt} disabled={busy} onChange={(e) => setPrompt(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void submit(); } }} />
          <div className="flex flex-wrap items-center justify-between gap-2"><span className="text-xs text-[var(--text-secondary)]">Enter to send · Shift+Enter for a new line</span><button type="submit" className="vk-btn vk-btn-accent" disabled={busy || !prompt.trim()}>{busy ? "Working…" : "Send prompt"}</button></div>
        </form>
      </div>
      <div id={`${id}-insights`} role="tabpanel" aria-labelledby={`${id}-insights-tab`} hidden={tab !== "insights"} className="space-y-3">
        <div className="flex flex-wrap gap-2"><button type="button" className="vk-btn vk-btn-secondary vk-btn-sm" disabled={busy} onClick={() => void perform(refreshLearned)}>Refresh</button><button type="button" className="vk-btn vk-btn-accent vk-btn-sm" disabled={busy || status?.capture_active || status?.worker_busy} onClick={() => void perform(async () => { const result = await retrainIntelligence(); await refreshLearned(); if (mounted.current) setNotice(`${result.capture_blocked ? "Capture-First: training paused. " : ""}${result.detail}`); })}>Retrain</button><button type="button" ref={resetRef} className="vk-btn vk-btn-danger vk-btn-sm" disabled={busy} onClick={() => setConfirmReset(true)}>Reset learned state</button></div>
        {confirmReset && <div role="alertdialog" aria-modal="false" aria-labelledby={`${id}-reset-title`} aria-describedby={`${id}-reset-detail`} className="vk-alert vk-alert-warning"><h3 id={`${id}-reset-title`}>Reset learned state?</h3><p id={`${id}-reset-detail`}>This clears learned models and insights. Captured runs and conversations are preserved.</p><div className="mt-2 flex flex-wrap gap-2"><button type="button" autoFocus className="vk-btn vk-btn-secondary vk-btn-sm" disabled={busy} onClick={closeReset}>Cancel reset</button><button type="button" className="vk-btn vk-btn-danger vk-btn-sm" disabled={busy} onClick={() => void perform(async () => { const result = await resetIntelligenceModels(); if (mounted.current) { closeReset(); setInsights(null); } await refreshLearned(); if (mounted.current) setNotice(`Cleared ${result.cleared_models} models and ${result.cleared_insights} insights.`); })}>Confirm reset</button></div></div>}
        {!insights ? <p className="text-sm">Learned state unavailable. Use Refresh to retry.</p> : <div className="space-y-4 text-sm">
          <section aria-label="Persisted insights"><h3 className="vk-card-title">Insights</h3>{!insights.insights.length && <p>No learned insights yet. Descriptive metrics remain available in Chat.</p>}{insights.insights.map((item) => <article key={item.insight_id} className="mt-2 rounded border border-[var(--border-subtle)] p-3"><h4 className="font-semibold">{readableText(item.title)}{item.stale ? " · Outdated" : ""}</h4><Narrative text={item.summary} /><p className="text-xs">{item.evidence_type.replace(/_/g, " ")} · {item.supporting_run_ids.length} supporting runs{item.segment_id ? ` · ${segmentLabel(item.segment_id)}` : ""}</p><p className="text-xs">Associations are not proof of causation.</p></article>)}</section>
          <section aria-label="Persisted anomalies"><h3 className="vk-card-title">Anomalies</h3>{!insights.anomalies.length && <p>No persisted anomaly scores yet.</p>}{insights.anomalies.map((item) => <p key={item.anomaly_id} className="mt-2">{item.segment_id ? segmentLabel(item.segment_id) : "Lap"}: {item.is_anomaly ? "Unusual segment" : "Within baseline"} · score {item.score} / threshold {item.threshold}{item.false_wall_impact_flag ? " · Possible wall impact" : ""}{item.stale ? " · Outdated" : ""}</p>)}</section>
          <section aria-label="Persisted baselines"><h3 className="vk-card-title">Baselines</h3>{!insights.baselines.length && <p>No learned baselines yet.</p>}{insights.baselines.map((item) => <p key={item.baseline_id}>{item.segment_id ? segmentLabel(item.segment_id) : "Lap"} · {item.metric_key.replace(/_/g, " ")}: median {item.median_val} · {item.sample_count} clean runs{item.stale ? " · Outdated" : ""}</p>)}</section>
          <section aria-label="Trained models"><h3 className="vk-card-title">Models</h3>{!insights.models.length && <p>No trained models yet. Collect clean runs to unlock learning.</p>}{insights.models.map((item) => <p key={item.model_id} className="mt-2">{item.model_kind.replace(/_/g, " ")} · {item.training_run_count} training runs · version {item.version}{item.stale ? " · Outdated" : ""}{item.invalidated_reason ? ` · ${item.invalidated_reason}` : ""}</p>)}</section>
        </div>}
      </div>
    </div>
  </section>;
}
