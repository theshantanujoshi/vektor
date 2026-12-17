# Comparability key migration

Map and seed identifiers now retain their exact case in comparability keys. Other
components keep their existing normalization. `ABC` and `abc` therefore form
separate coaching groups.

Existing scope keys are not rewritten when the application opens a library. Raw
runs remain readable by ID. If stored run keys or related history still use an
incompatible key, grouped analysis, practice, narration, overlays, projections,
and analytical indexing fail closed with `COMPARABILITY_MIGRATION_REQUIRED`.
An interrupted migration marker also prevents activation.

## Create a separate migrated copy

Stop Vektor, its watcher, narrator, and intelligence workers before copying. Finish
or cancel pending deletions and unresolved pin or watcher requeue operations first.
Reconcile hypothesis cohorts until every durable sync state is `in_sync`.
The command also takes the library lifecycle lock, but independent applications
must remain stopped throughout this offline operation.

Run from the repository with its Python environment:

```powershell
.venv/Scripts/python.exe -m vektor.storage.comparability "D:/path/to/library" "D:/path/to/new-library"
```

The destination must be a new directory outside the source tree. The source stays
unchanged. The command creates SQLite backup snapshots, copies observations and
other library files, and rewrites consistent scope fields across all databases,
nested JSON payloads, and preferences. Owned observation and model artifact paths
inside the library point to the new location. Stable hypothesis and snapshot IDs
remain unchanged; recognized legacy snapshots receive explicit owner IDs so their
deletion ownership remains intact.

The destination contains:

- `.comparability-backup/`: original SQLite snapshots taken before rewriting.
- `comparability-migration.json`: the source location and applied key mapping.

A private staging directory carries an incomplete marker until all database and
JSON updates finish and readiness checks pass. The command publishes the destination
with a final directory rename. Owned archives are checked for containment, existence, and ZIP integrity. Source
links and reparse points are refused. An error leaves no partially published
destination.
A failed or interrupted private staging directory must not be used as a library.
Repeating migration into another new directory is supported.

After reviewing the copy, point `VEKTOR_HOME` or the application's explicit data
path at the destination and start the application. Keep the original library until
the migrated history, reference groups, practice sessions, and deletion behavior
have been reviewed. This command does not change running application configuration.

## Missing context and ambiguous history

A legacy key can be remapped automatically only when its surviving contexts agree
on one exact-case destination. A group containing distinct identifiers that differ
only in case is rejected. Rebuild those map groups from their source captures in
separate clean libraries, preserving their deletion history with reviewed mappings.
Do not assign one replacement key to a mixed group.

Finalized legacy tombstones and other records may retain only a digest after their
original run context has been removed. The command refuses to guess that context.
For records whose exact original scope can be established from a trusted backup or
capture, supply a JSON object mapping the reported old digest to its exact new digest:

```json
{
  "old-key-from-error": "reviewed-new-comparability-key"
}
```

```powershell
.venv/Scripts/python.exe -m vektor.storage.comparability "D:/path/to/library" "D:/path/to/new-library" --key-mapping "D:/path/to/reviewed-mapping.json"
```

Compute the new digest with `RunContext.comparability_key()` using the original
case-sensitive map identifier and original game, category, ruleset, patch, and
timing method. A mapping that conflicts with surviving context is refused. A scalar
mapping cannot resolve a legacy bucket containing several different exact-case maps.

Until history is migrated, deletion checks also accept the old case-folded key and
old parser telemetry fingerprint. These are deletion-only aliases: they are never
used to group coaching or analytical data. This conservative compatibility can
suppress identical telemetry from a map whose identifier differs only in case when
a finalized legacy tombstone no longer contains enough context to distinguish them.
It prevents a parser/key upgrade from silently reimporting deleted telemetry.
