"""Game-agnostic adapter interface and registry."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from runlens.core.schema import (
    CanonicalRun,
    InferredDecision,
    NormalizedEvent,
    RawObservation,
    RunContext,
)

if TYPE_CHECKING:
    from runlens.alignment.segments import TrackSegment
    from runlens.alignment.spatial import AlignedTrajectory


@runtime_checkable
class GameAdapter(Protocol):
    """Contract implemented by each game-specific signal translator."""

    adapter_id: str
    adapter_version: str
    supported_games: tuple[str, ...]

    def ingest_file(
        self,
        path: Path,
        *,
        player_id: str,
        is_reference: bool = False,
        context_overrides: dict[str, Any] | None = None,
    ) -> CanonicalRun:
        """Load and normalize raw telemetry or replay data into Layers 1-4."""
        ...

    def normalize_events(
        self,
        context: RunContext,
        observations: list[RawObservation],
    ) -> list[NormalizedEvent]:
        """Extract deterministic Layer 2 events from Layer 1 observations."""
        ...

    def infer_decisions(
        self,
        context: RunContext,
        events: list[NormalizedEvent],
        observations: list[RawObservation],
        *,
        aligned: AlignedTrajectory | None = None,
        segments: list[TrackSegment] | None = None,
    ) -> list[InferredDecision]:
        """Derive lean Layer 3 decisions with confidence and evidence refs."""
        ...


class AdapterRegistry:
    """Registry mapping game identifiers to adapter instances."""

    def __init__(self) -> None:
        self._adapters: dict[str, GameAdapter] = {}

    def register(self, adapter: GameAdapter) -> None:
        for game in adapter.supported_games:
            self._adapters[game.strip().lower()] = adapter

    def get_for_game(self, game: str) -> GameAdapter:
        key = game.strip().lower()
        if key not in self._adapters:
            raise KeyError(f"No GameAdapter registered for game '{game}'")
        return self._adapters[key]

    def supported(self) -> list[str]:
        return sorted(self._adapters)
