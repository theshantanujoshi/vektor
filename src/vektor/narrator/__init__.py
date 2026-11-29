"""M3 local LLM coaching narrator package, strictly downstream of M1/M2 math."""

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

__all__ = [
    "ActionCueOutput",
    "EndpointProbeStatus",
    "GroundingReport",
    "HypothesisVerifyOutput",
    "HypothesisVerifyPayload",
    "NarrationRecord",
    "NarrationScope",
    "NarrationStatus",
    "NarratorConfig",
    "NarratorEndpointStatus",
    "NarratorLock",
    "NarratorLockOwner",
    "NarratorPrefs",
    "NarratorPrefsStore",
    "NarratorStore",
    "PROMPT_VERSION",
    "RunDebriefOutput",
    "RunDebriefPayload",
    "RunNotAnalyzedError",
    "VALIDATOR_VERSION",
    "build_hypothesis_verify_payload",
    "build_run_debrief_payload",
    "compute_input_hash",
    "render_deterministic_fallback",
    "render_narration_markdown",
    "resolve_narrator_config",
]
