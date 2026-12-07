# Back up a library and recover an interrupted deletion

Use **Practice → Run management → Delete run** or the staged CLI command to remove a run. Exclusion keeps the stored lap and removes it from practice calculations. Permanent deletion removes its canonical data and creates an ingestion tombstone. The original registered capture remains unless you request source cleanup. [Practice lifecycle](../technical/practice-lifecycle.md)

## Back up a library

1. Stop Vektor UI, the standalone watcher, narration workers and live capture before copying the library. This keeps the SQLite files, archives and preferences in a consistent state.
2. Set the source to the data directory the running commands used. If they passed `--data-dir`, use that location. The example below uses `VEKTOR_HOME` or the default.
3. Copy the complete data directory and any external capture directories you want to preserve.

   ```powershell
   $vektorSource = if ($env:VEKTOR_HOME) { $env:VEKTOR_HOME } else { Join-Path $env:USERPROFILE ".vektor" }
   $vektorBackup = Join-Path "<backup-root>" ("vektor-" + (Get-Date -Format "yyyyMMdd_HHmmss"))
   New-Item -ItemType Directory -Path $vektorBackup -ErrorAction Stop | Out-Null
   Copy-Item -Recurse -LiteralPath $vektorSource -Destination (Join-Path $vektorBackup "library") -ErrorAction Stop
   ```

4. To inspect the backup, open a copy with `vektor ui --data-dir <copied-library> --no-watch` so the backup's registered watcher paths stay idle. Confirm that expected laps and observation archives are present. [Data layout](configuration-and-data-layout.md)

## Inspect and resolve a deletion

When deletion starts, the service records a pending operation, marks relevant watcher receipts, and deletes canonical data. It then handles file cleanup and finalizes the tombstone. Startup reconciliation resumes from these checkpoints. Inspect **Deletion history** or `vektor tombstone list` to find the relevant record. The API also reports the pending stage. [Storage and consistency](../technical/storage-and-consistency.md)

| Situation | Action |
| --- | --- |
| Canonical data still exists and the stage permits cancellation | Use **Cancel deletion** or `vektor run cancel-delete <run_id>`. Review the rollback result. A watcher conflict can leave receipts unchanged so the service preserves a concurrent update. |
| Reconciliation reports an ambiguous deletion | Review the evidence and choose **Cancel** or **Finalize** with a recorded reason. The CLI entry point is `vektor run resolve-delete <run_id> --action <finalize-or-cancel> --reason "<reason>"`. Finalization requires the canonical run to be absent. |
| The tombstone is active and you intend to recover the lap | Use **Allow reimport** or `vektor tombstone restore <tombstone_id> --reason "<reason>"`. Then import a surviving capture. `--requeue-watcher` requests a retry for eligible existing receipts. |
| The original capture and observation archive are gone | Use a backup that contains the data. A tombstone restoration clears a future-ingestion block. |

Cited references require explicit `--force`. Deleting one can prune shared attributions and snapshots, remove dependent hypotheses, or invalidate a verdict that lost evidence. Deleting a run leaves historical narration records in `narrator.db`. [Deletion service](../../src/vektor/practice/deletions.py) · [CLI reference](cli-reference.md)
