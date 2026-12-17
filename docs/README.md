# Vektor documentation

Start with the sample laps to see the workflow from capture through verification. The terminal demo runs in a temporary library. The browser workstation also lets you keep a library across sessions. [Quickstart](../README.md)

## Driver and operator guides

| Task | Guide |
| --- | --- |
| Install the backend, build the workstation or run Vite during development | [Setup and development](operations/setup-and-development.md) |
| Record a finish or display coaching cues in Trackmania | [Openplanet setup on Windows](openplanet_setup.md) |
| Inspect a capture or produce a compatible file | [Telemetry and overlay brief formats](telemetry_format.md) |
| Import laps, manage sessions, stage follow-ups or run the watcher from a terminal | [CLI reference](operations/cli-reference.md) |
| Choose a data directory or configure the optional narrator | [Configuration and local files](operations/configuration-and-data-layout.md) |
| Exclude a run, back up a library or recover an interrupted deletion | [Deletion, backup and recovery](operations/deletion-backup-and-recovery.md) |
| Upgrade a library to exact-case map identifiers | [Comparability key migration](operations/comparability-migration.md) |
| Investigate a missing capture, unavailable narrator or blocked operation | [Troubleshooting](troubleshooting.md) · [Operational limits](operations/limitations-and-failure-modes.md) |

## Implementation reference

- [Problem statement](../PROBLEM_STATEMENT.md) and [architecture](../ARCHITECTURE.md) explain what Vektor measures and how its components fit together.
- [Ingestion and schema](technical/ingestion-and-schema.md) covers supported inputs, the five analytical layers and comparability.
- [Pipeline and verification](technical/pipeline-and-verification.md) covers spatial alignment, attribution, the verdict thresholds and optional narration.
- [Practice lifecycle](technical/practice-lifecycle.md) covers sessions, progression eligibility, cohort verification and deletion fences.
- [Storage and consistency](technical/storage-and-consistency.md) describes the SQLite databases, observation archives, preferences and transaction boundaries.
- [HTTP API and frontend](technical/api-and-frontend.md) describes the local endpoints and the React views that use them.
- [Testing and acceptance](operations/testing-and-acceptance.md) gives commands for running checks in a fresh data directory.

## Milestone records

The [M4 runtime record](M4_RUNTIME_ACCEPTANCE.md) documents the offline verification and the two completed Trackmania laps used to exercise session assignment, curation, deletion and reimport. The [Slice 1 record](m4/M4_STATUS_AND_SLICE1.md), [original slice roadmap](m4/SLICES_2_TO_5_ROADMAP.md) and [workstation design brief](UI_OVERHAUL_PLAN.md) explain the earlier checkpoints.

Earlier results are recorded in [M1 analytical acceptance](M1_ACCEPTANCE.md), the [M2-C HUD checklist](M2C_RUNTIME_ACCEPTANCE.md) and [M3 narrator and live bridge acceptance](M3_RUNTIME_ACCEPTANCE.md).
