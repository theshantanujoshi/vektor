"""M3 local LLM coaching narrator package, strictly downstream of M1/M2 math."""

from vektor.narrator.client import (
    ContextBudgetError,
    EndpointOfflineError,
    GenerationResult,
    LocalOpenAIClient,
    ModelUnavailableError,
    RemoteEndpointRejectedError,
    validate_base_url,
)
from vektor.narrator.config import NarratorPrefsStore, resolve_narrator_config
from vektor.narrator.db import NarratorStore
from vektor.narrator.locking import NarratorLock, NarratorLockOwner
from vektor.narrator.models import (
    PROMPT_VERSION,
    VALIDATOR_VERSION,
    ActionCueOutput,
    EndpointProbeStatus,
    GroundingReport,
    HypothesisVerifyOutput,
    HypothesisVerifyPayload,
    NarrationRecord,
    NarrationScope,
    NarrationStatus,
    NarratorConfig,
    NarratorEndpointStatus,
    NarratorPrefs,
    RunDebriefOutput,
    RunDebriefPayload,
)
from vektor.narrator.payloads import (
    RunNotAnalyzedError,
    build_hypothesis_verify_payload,
    build_run_debrief_payload,
    compute_input_hash,
    render_deterministic_fallback,
    render_narration_markdown,
)
from vektor.narrator.prompts import build_narration_messages, build_repair_messages
from vektor.narrator.service import NarratorService
from vektor.narrator.validator import run_grounded_generation, validate_grounded_output
from vektor.narrator.worker import NarratorWorkerService

__all__ = [
    "ActionCueOutput",
    "ContextBudgetError",
    "EndpointOfflineError",
    "EndpointProbeStatus",
    "GenerationResult",
    "GroundingReport",
    "HypothesisVerifyOutput",
    "HypothesisVerifyPayload",
    "LocalOpenAIClient",
    "ModelUnavailableError",
    "NarrationRecord",
    "NarrationScope",
    "NarrationStatus",
    "NarratorConfig",
    "NarratorEndpointStatus",
    "NarratorLock",
    "NarratorLockOwner",
    "NarratorPrefs",
    "NarratorPrefsStore",
    "NarratorService",
    "NarratorStore",
    "NarratorWorkerService",
    "PROMPT_VERSION",
    "RemoteEndpointRejectedError",
    "RunDebriefOutput",
    "RunDebriefPayload",
    "RunNotAnalyzedError",
    "VALIDATOR_VERSION",
    "build_hypothesis_verify_payload",
    "build_narration_messages",
    "build_repair_messages",
    "build_run_debrief_payload",
    "compute_input_hash",
    "render_deterministic_fallback",
    "render_narration_markdown",
    "resolve_narrator_config",
    "run_grounded_generation",
    "validate_base_url",
    "validate_grounded_output",
]
