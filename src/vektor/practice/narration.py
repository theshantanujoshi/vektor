"""Apply practice eligibility at the narrator's enqueue boundary."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from vektor.core.schema import CoachingHypothesis
from vektor.narrator.models import NarrationRecord, NarrationScope
from vektor.narrator.service import NarratorService
from vektor.pipeline import RunExcludedError
from vektor.practice.tombstones import (
    assert_runs_not_deleting,
    lifecycle_operation_lock,
    list_excluded_run_ids,
)
from vektor.storage.store import LocalRunStore


def assert_practice_runs_eligible(base_dir: Path, run_ids: list[str]) -> None:
    assert_runs_not_deleting(base_dir, run_ids)
    excluded = list_excluded_run_ids(base_dir)
    for run_id in run_ids:
        if run_id in excluded:
            raise RunExcludedError(run_id)


def hypothesis_citations(store: LocalRunStore, hypothesis: CoachingHypothesis) -> set[str]:
    ids = set(hypothesis.baseline_run_ids) | set(hypothesis.followup_run_ids)
    if hypothesis.track_snapshot_id:
        ids.update(store.snapshot_reference_ids(hypothesis.track_snapshot_id))
    for run_id in hypothesis.baseline_run_ids:
        for attr in store.list_attributions(run_id):
            if attr.attribution_id == hypothesis.attribution_id:
                ids.update(attr.reference_run_ids)
    return ids


def check_narration_target(store: LocalRunStore, scope: NarrationScope, target_id: str) -> None:
    if scope == "hypothesis_verify":
        cited = hypothesis_citations(store, store.load_hypothesis(target_id))
    else:
        assert_practice_runs_eligible(store.base_dir, [target_id])
        run = store.load_run(target_id)
        key = run.context.comparability_key()
        cited = {target_id, *store.snapshot_reference_ids(f"snap_{target_id}_{key}")}
        for attr in store.list_attributions(target_id):
            cited.update(attr.reference_run_ids)
        for hypothesis in store.list_hypotheses(comparability_key=key):
            if target_id in hypothesis.baseline_run_ids or hypothesis.hypothesis_id.startswith(
                f"hyp_{target_id}_"
            ):
                cited.update(hypothesis_citations(store, hypothesis))
    assert_practice_runs_eligible(store.base_dir, sorted(cited))


class PracticeNarratorService(NarratorService):
    """Serialize payload validation and enqueue with deletion and curation."""

    def enqueue(
        self,
        *,
        scope: NarrationScope,
        target_id: str,
        force: bool = False,
        overrides: Mapping[str, Any] | None = None,
    ) -> tuple[NarrationRecord, bool]:
        with lifecycle_operation_lock(self.run_store.base_dir):
            check_narration_target(self.run_store, scope, target_id)
            return super().enqueue(
                scope=scope, target_id=target_id, force=force, overrides=overrides
            )
