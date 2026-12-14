import { requestJson } from "./client";
import type { AssistantChatResponseDTO, AssistantWorkspaceContext, ConversationDetailDTO, ConversationSummaryDTO, IntelligenceInsightsDTO, IntelligenceRetrainDTO, IntelligenceStatusDTO } from "../types/intelligence";

const root = "/api/intelligence";
export const fetchIntelligenceStatus = () => requestJson<IntelligenceStatusDTO>(`${root}/status`);
export const sendAssistantMessage = (message: string, context: AssistantWorkspaceContext, conversationId?: string | null) => requestJson<AssistantChatResponseDTO>(`${root}/chat`, {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ conversation_id: conversationId ?? null, message, context }),
});
export async function fetchConversations(): Promise<ConversationSummaryDTO[]> {
  const data = await requestJson<ConversationSummaryDTO[] | { conversations: ConversationSummaryDTO[] }>(`${root}/conversations`);
  return Array.isArray(data) ? data : data.conversations;
}
export const fetchConversation = (id: string) => requestJson<ConversationDetailDTO>(`${root}/conversations/${encodeURIComponent(id)}`);
export const deleteConversation = (id: string) => requestJson<{ deleted: boolean; conversation_id: string }>(`${root}/conversations/${encodeURIComponent(id)}`, { method: "DELETE" });
export function fetchIntelligenceInsights(comparabilityKey?: string | null, playerId = "local_player") {
  const params = new URLSearchParams({ player_id: playerId });
  if (comparabilityKey) params.set("comparability_key", comparabilityKey);
  return requestJson<IntelligenceInsightsDTO>(`${root}/insights?${params}`);
}
export const retrainIntelligence = () => requestJson<IntelligenceRetrainDTO>(`${root}/retrain`, { method: "POST" });
export const resetIntelligenceModels = () => requestJson<{ cleared_models: number; cleared_insights: number }>(`${root}/reset-models`, { method: "POST" });
