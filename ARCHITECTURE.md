# Vektor architecture

The Python backend owns the run library, analysis and practice state. The Typer CLI calls these services directly. The React workstation uses FastAPI on loopback. The in-game HUD consumes a compiled brief and evaluates cues during driving. [HTTP and frontend reference](docs/technical/api-and-frontend.md)

## Following one lap

| Step | What happens | Implementation |
| --- | --- | --- |
| Capture or import | Openplanet's native plugin and the Data Sender bridge write telemetry files. The folder watcher checks readiness and records an ingest receipt. A CLI import or browser upload can also supply a capture. | [Native plugin](plugins/openplanet_vektor), [Data Sender bridge](src/vektor/overlay/datasender.py), [watcher](src/vektor/watcher) |
| Normalize and store | The Trackmania adapter parses observations and derives events, decisions and a run outcome. Ingestion checks deletion fences and tombstones before the store writes SQLite metadata and a compressed observation archive. Eligible player runs can join an open session. | [Trackmania adapter](src/vektor/adapters/trackmania), [pipeline](src/vektor/pipeline.py), [run store](src/vektor/storage/store.py) |
| Compare | Analysis aligns the player and references on a common distance axis, computes segment outcomes, ranks likely factors and records hypotheses. A track snapshot preserves the geometry used for comparison. | [Alignment](src/vektor/alignment), [attribution](src/vektor/attribution), [coaching report](src/vektor/coaching/composer.py) |
| Practice and verify | The practice service manages sessions, eligibility, cohorts and staged follow-ups. Both explicit run lists and staged verification use the deterministic hypothesis evaluator. | [Practice service](src/vektor/practice/service.py), [cohorts](src/vektor/practice/cohorts.py), [hypothesis loop](src/vektor/hypothesis/loop.py) |
| Present feedback | The browser requests projections and can replay a recorded run through the HUD. Live HUDs use the brief's track points and cues. An explicit debrief request queues a separate narrator job. | [Projections](src/vektor/web/projections.py), [overlay](src/vektor/overlay), [narrator](src/vektor/narrator) |

## Evidence and consistency

The five analytical layers are raw observations, normalized events, inferred decisions, segment outcomes and performance attributions. Each carries provenance. Track geometry and reference racing lines have separate representations. A six-field comparability key keeps different maps, rulesets and timing contexts apart. [Canonical data model](docs/technical/ingestion-and-schema.md)

Direct analysis and verification use a read/compute/commit sequence and recheck inputs under the lifecycle lock before saving. Staged cohort verification takes the lock around evidence selection and the verdict checkpoint sequence. A protected write persists the terminal verdict. The optional narrator receives derived evidence after analysis, and its output passes through a grounding check. [Pipeline and verification](docs/technical/pipeline-and-verification.md)

`vektor.db` and the observation archives hold canonical runs and analytical results. `practice.db` holds session membership, curation, cohorts, tombstones and recovery checkpoints. The watcher owns its receipts, the narrator owns its job records, and a separate generation journal ties overlay pins to edits of the preferences file. [Storage and consistency](docs/technical/storage-and-consistency.md)

A staged deletion spans multiple stores and files. It takes the deletion execution lock before the lifecycle lock, commits checkpoints, and uses those records during startup recovery. An interruption can require an operator decision when the available evidence cannot establish what happened. [Practice lifecycle](docs/technical/practice-lifecycle.md) · [Recovery runbook](docs/operations/deletion-backup-and-recovery.md)

## Runtime interfaces

- The server installs both the analytical router and the practice router, reconciles practice state on startup, and can host a watcher and a narrator worker. Separate process locks coordinate those workers with standalone commands. [Application factory](src/vektor/web/app.py)
- The workstation shares run and segment selection across the lap review, charts and attributions. Practice adds session management, a timing sheet, personal-best progression, cohort verification and deletion history. [React application](frontend/src/App.tsx)
- The CLI supports import, analysis, verification, practice operations, capture, watcher management and narration. [CLI reference](docs/operations/cli-reference.md)
