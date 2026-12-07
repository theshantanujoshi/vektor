# Operational limits

## Capture and analysis

Vektor's adapter targets Trackmania (2020) single-player time trials. The schema has abstractions for other games. Recorded telemetry is required for analysis. Binary `.Replay.Gbx` support extracts header information only. Public benchmark client tests use mocked HTTP. [Ingestion and schema](../technical/ingestion-and-schema.md)

The Windows Data Sender bridge and the native Openplanet plugin are separate capture paths. Data Sender writes a finalized file on a detected finish with sufficient samples. The native plugin requires Developer Signature Mode. A live brief requires a reference in the selected map context. The live compiler uses stored reference roles, while practice progression and pipeline analysis apply their own curation checks. [Openplanet setup](../openplanet_setup.md)

Wall-impact events are inferred from abrupt deceleration. Review those events as telemetry-derived signals. They affect run validity and personal-best progression. Attribution estimates include bounds, alternatives and sample counts. [Trackmania adapter](../../src/vektor/adapters/trackmania/adapter.py) · [Analysis and verification](../technical/pipeline-and-verification.md)

## Local resources and workers

A model server competes with Trackmania for resources. The M3 live record documents one run on a 4 GiB GPU, and the M4 record describes separate game crashes during capture. Those records apply to the tested machines and settings. Vektor defaults `OPENBLAS_NUM_THREADS` to one when the environment leaves it unset. [M3 runtime record](../M3_RUNTIME_ACCEPTANCE.md) · [M4 runtime record](../M4_RUNTIME_ACCEPTANCE.md)

A standalone watcher and the workstation can share a library. Only one holds the watcher lock. The workstation observes an external watcher and reports `WATCHER_EXTERNAL` for pause, resume and rescan. SQLite writer contention or practice lock contention can time out. [Local storage](../technical/storage-and-consistency.md)

## Recovery limits

Recovery uses application-managed checkpoints and cooperating writers. Direct edits to SQLite or preferences can produce an ambiguous operation requiring operator resolution. Partial, unreadable or inconsistent practice state can block lifecycle operations. Restoring a tombstone enables reimport when a surviving capture is available. [Backup and recovery](deletion-backup-and-recovery.md)
