# Practice sessions, progression and recovery

A session groups laps for one player and comparability key. A hypothesis cohort selects the attempts used to test one drill. Opening a session starts collecting matching laps. Verifying a cohort is a separate, explicit action. [Practice service](../../src/vektor/practice/service.py) · [Cohort service](../../src/vektor/practice/cohorts.py)

## Follow a practice session

1. Import a player lap and read the comparability key from the ingest output or `vektor history`. In the workstation, choose **Practice** and select the player and track group.
2. Start a session. In the workstation, choose whether to close the existing open session. The CLI closes it by default. Passing `--keep-existing` reports a conflict when that scope already has an open session.
3. Subsequent eligible player imports and watcher ingests join the matching open session automatically. To include earlier laps, assign them individually or backfill unassigned player runs into an imported session. A split moves selected members to a separate session.
4. Review the timing sheet and the personal-best report. The sheet lists player captures for the selected session or all captures in the scope. Progression spans sessions for the player and comparison group, includes eligible unassigned laps, and orders them by creation time with run ID as a tie-breaker. [Session commands](../operations/cli-reference.md) · [Timing sheet](../../frontend/src/components/PracticeTimingSheet.tsx)

A progression point requires a completed, valid, non-reference run that is eligible for practice. Excluded runs and pending deletions are filtered out. The Trackmania adapter marks runs with a respawn or inferred wall impact invalid. A session can therefore show two finishes and no personal best. This happened in the live check with the 20.364 s and 20.315 s laps. [Trackmania adapter](../../src/vektor/adapters/trackmania/adapter.py) · [M4 runtime evidence](../M4_RUNTIME_ACCEPTANCE.md)

## Verify a cohort

Start testing a hypothesis, link sessions or stage individual runs, and inspect the staged list. A cohort can have explicit include and exclude overrides. Baseline runs, reference runs and runs from other comparison groups are ineligible. Run-level exclusion also removes a run from staged verification. Use `vektor verify <hypothesis_id> --staged` for the full cohort, or add `--only-session <session_id>` for a linked session. [CLI reference](../operations/cli-reference.md)

Verification records the selected follow-ups, rechecks eligibility at commit, and uses the same evaluator as explicit `--runs` verification. If recovery finds a terminal verdict without the matching cohort checkpoint, it records `ambiguous_verdict`. Inspect the stored outcome and use `vektor cohort acknowledge <hypothesis_id>` to acknowledge it. Acknowledgement does not rerun the experiment. [Cohort implementation](../../src/vektor/practice/cohorts.py) · [Verdict rules](pipeline-and-verification.md)

## Curation and deletion

| Operation | Effect |
| --- | --- |
| Exclude or restore a run | Change its curation status. The canonical run and observations stay in the library. |
| Change reference status | Change eligibility for future comparisons. Reference runs are omitted from personal-best progression. |
| Delete a run | Record a pending deletion and snapshot, mark watcher receipts, remove canonical evidence, handle observation and optional source cleanup, then finalize a tombstone. Cited references require explicit force. |
| Cancel a pending deletion | Available while canonical data still exists and the stage permits it. Watcher rollback checks the saved revision and receipt batch. A conflict preserves the changed receipts and appears in the cancellation report. |
| Restore a tombstone | Permit future ingestion. Supply a surviving capture for reimport, or request watcher requeue when restoring the tombstone. Reimport creates run data again. |

Source cleanup is opt-in and checks paths and capture identity. The deletion report distinguishes the observation archive, source-file outcomes and pin cleanup. Removing cited evidence can prune attributions, delete dependent hypotheses, or reset a surviving verdict to proposed. [Deletion service](../../src/vektor/practice/deletions.py) · [Backup and recovery](../operations/deletion-backup-and-recovery.md)

## Storage protections

- `practice.db` schema version 2 contains session membership, curation, cohorts, deletion checkpoints, tombstones, pending pin clears and watcher requeues. The store initializes or migrates supported schemas and rejects inconsistent metadata. [Practice store](../../src/vektor/practice/db.py) · [Schema](../../src/vektor/practice/schema.py)
- Active tombstones match a run ID globally or a canonical telemetry fingerprint within its comparability group. The fingerprint normalizes observation data and omits run ID, player and reference status. For legacy records with only a raw-file digest, ingestion can hash the source bytes after a scoped lookup. [Fingerprints](../../src/vektor/practice/fingerprint.py) · [Guard readers](../../src/vektor/practice/tombstones.py)
- Cooperating writers take the deletion execution lock before the lifecycle lock when both are needed. SQLite transactions apply to individual databases. Startup reconciliation resumes recorded work or reports an unresolved state. [Storage and consistency](storage-and-consistency.md)
- The API and practice CLI use a durable pin-generation journal. A pending clear checks the captured identity and the live pin before modifying preferences. A newer pin supersedes the old request. Legacy or unverifiable identity defers the clear. [Pin executor](../../src/vektor/practice/pins.py) · [Generation journal](../../src/vektor/practice/generations.py)
