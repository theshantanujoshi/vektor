# Vektor Problem Statement, Goals & Non-Goals

## 1. Original Problem

Most telemetry tools for precision racing games show raw speed/time traces, delta bars, or unstructured leaderboard ghosts without separating *where* a player lost time from *why* they lost it or *whether* changing an input actually worked on subsequent attempts:

- **Noisy trace comparisons mask root causes:** Slow exit speed caused by late braking or an early wall tap propagates downstream as carry-over deficit across subsequent straightaways. Comparing per-corner deltas without onset/carryover decomposition directs players to practice the wrong corner.
- **Alternative valid racing lines look like "errors":** Simple single-ghost centerline comparisons flag faster alternative apexes or inside/outside lines inside the track corridor as route deviations.
- **Unfalsifiable coaching advice:** Qualitative tips ("brake earlier", "carry more speed")—especially when generated unconstrained by an LLM—invent metrics, conflate normal lap-to-lap noise with real progress, and lack testable behavioral predicates.
- **Telemetry privacy & licensing hazards:** Uploading gameplay telemetry to cloud analytics services breaks local ownership, while training models on community leaderboards (e.g., TMX / TMTAS) violates non-commercial / benchmark-only community permissions.
- **Lifecycle corruption risks:** Deleting runs or toggling reference status without cross-store locking, cascade rules, and tombstones creates dangling attributions, resurrected captures via file watchers, and ungrounded or stale verdicts.

---

## 2. Project Goals

1. **5-Layer Deterministic Attribution Pipeline:** Transform raw 60 Hz observations (`RawObservation`) through `NormalizedEvent`, `InferredDecision`, and `SegmentOutcome` into bounded `PerformanceAttribution` factors with explicit `Provenance` and upstream onset / carryover decomposition.
2. **Track Geometry vs. Racing Lines:** Model physical track corridors (`TrackGeometry`) independently from one or more reference lines (`ReferenceLine`) so valid alternative racing lines inside the track are respected.
3. **Falsifiable Hypothesis Verification Loop:** Convert top attributions into concrete `CoachingHypothesis` objects with quantitative `BehaviorPredicate` targets, evaluated empirically (`evaluate_hypothesis()`) against baseline `95%` noise intervals (`SUPPORTED`, `REFUTED`, `INCONCLUSIVE`, `NOT_EXECUTED`).
4. **Local-First Execution & Strict Privacy:** Store telemetry, SQLite state, and preferences locally under `~/.vektor` (or `VEKTOR_HOME`). Restrict LLM narration cleanly to loopback endpoints (`allow_remote=False` default) with grounded numeric validation so telemetry never leaves the operator's machine unintentionally.
5. **Respect Non-ML Public Licenses:** Tag public TMX/TMTAS imports with `PublicSourcePolicy` (`allowed_uses=["benchmark_comparison"]`, `ml_training_allowed=False`) and preserve strict `ruleset` isolation (`standard_no_tas` vs `tas`).
6. **Crash-Safe Practice Lifecycle (M4 Program Goal):** Ensure operator deletions, soft exclusions, reference changes, and multi-session verification remain strictly serialized and referentially consistent across SQLite databases, NumPy archives, and watcher receipts (foundation merged in **M4 Slice 1** at `41ec08b`).

---

## 3. Explicit Non-Goals

- **Not a cloud service or social leaderboard:** Vektor provides no multi-tenant hosting, telemetry upload cloud, or remote account system; FastAPI CORS is restricted to local Vite development origins.
- **Not an autonomous auto-verifier during gameplay:** In-game overlay HUD flashes (`[PASSED]`, `[MISSED]`, `[INFO]`) are informational only and never automatically flip hypotheses to terminal verified statuses.
- **Not an AI/ML training pipeline on public replays:** TMX and TMTAS data are strictly restricted to deterministic benchmark comparisons (`ml_training_allowed=False`), and M3 uses local pretrained models strictly for explanation/phrasing of already-computed deterministic facts.
- **Not a universal replay binary decoder or multi-game engine today:** While the core schema is game-agnostic (`RunContext.game`), only Trackmania (2020) adapters are implemented (`telemetry_extraction_supported=False` for binary `.Replay.Gbx` frames); multi-lap, multiplayer, VOD computer vision, and other games remain out of current scope.
- **Not unconstrained LLM chat:** `NarratorService` generates bounded structured JSON (`RunDebriefOutput`, `HypothesisVerifyOutput`) directly tied to database IDs and grounded numeric ranges—freeform speculative coaching outside verified attributions is rejected.
