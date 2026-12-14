"""HTTP contracts for the local hybrid intelligence workspace."""

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from vektor.intelligence.assistant import AssistantService, AssistantWorkspaceContext
from vektor.web.routes import ApiError


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversation_id: str | None = None
    message: str = Field(min_length=1, max_length=12000)
    context: AssistantWorkspaceContext = Field(default_factory=AssistantWorkspaceContext)


def create_intelligence_router(service: AssistantService) -> APIRouter:
    router = APIRouter(prefix="/api/intelligence", tags=["intelligence"])

    @router.get("/status")
    def status():
        return service.get_status()

    @router.get("/insights")
    def insights(comparability_key: str | None = None, player_id: str | None = None):
        return service.list_insights(comparability_key, player_id)

    @router.get("/conversations")
    def conversations():
        return {"conversations": service.list_conversations()}

    @router.get("/conversations/{conversation_id}")
    def conversation(conversation_id: str):
        result = service.get_conversation(conversation_id)
        if result is None:
            raise ApiError(404, "NOT_FOUND", "Conversation not found.")
        return result

    @router.delete("/conversations/{conversation_id}")
    def delete(conversation_id: str):
        if not service.delete_conversation(conversation_id):
            raise ApiError(404, "NOT_FOUND", "Conversation not found.")
        return {"deleted": True, "conversation_id": conversation_id}

    @router.post("/chat")
    def chat(body: ChatRequest):
        try:
            return service.chat(body.conversation_id, body.message, body.context.model_dump())
        except KeyError as exc:
            raise ApiError(404, "NOT_FOUND", "Conversation not found.") from exc

    @router.post("/retrain")
    def retrain():
        return service.retrain()

    @router.post("/reset-models")
    def reset_models():
        return service.reset_models()

    return router
