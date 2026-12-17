# Ponytail audit remediation

Work branch: `fix/ponytail-audit`. No remote push is part of this work.
Regression fixtures and temporary libraries use D:; the live library is not reset.

| # | Finding | Remediation and verification |
|---|---|---|
| 1 | Official finish lost during capture/import | Result metadata and official clock boundary tests |
| 2 | Incomplete runs treated as completed | Explicit completion evidence; missing evidence is incomplete |
| 3 | NPZ replaced before SQLite commit | Immutable archives; rollback and interrupted-write tests |
| 4 | Changed run inputs retain old analysis | Conflicting IDs rejected; derived-only analysis update contract |
| 5 | Foreign browser writes / DNS rebinding | Loopback Host and write Origin checks before body reads |
| 6 | Assistant accepts prompt numbers / swapped measurements | Receipt-bound validation; deterministic numerical presentation |
| 7 | Excluded references survive cached projections | Lifecycle-fenced eligibility checks for all geometry citations |
| 8 | LLM generation during capture | Gate every planning, synthesis, repair, and narrator request |
| 9 | Watcher error reporting kills worker | Guard failure persistence and retry on next bounded sweep |
| 10 | Selected lap incorrectly narrows cohort queries | Selected-run context is optional scope, cohort queries stay comparable |
| 11 | Case-insensitive map identifiers collide | Case-preserving identity, source-preserving offline migration, and deletion-only legacy aliases |
| 12 | Repeated archive decompression during indexing | Verified source digests cache canonical fingerprints |
| 13 | Descending query ignored before limit | Order before limit with explicit direction |
| 14 | Ownership released while workers remain alive | Shutdown returns completion status; exit releases ownership |
| 15 | Reload drops library and watcher options | Importable factory receives serialized parent options |
| 16 | Unused HUD clock state | Remove obsolete native and bridge assignments |

Independent reviews covered immutable archives, reference eligibility, runtime ownership, local HTTP boundaries, and migration remapping. They caught import-timestamp idempotency, orphan scan starvation, native capture publication, stale narrator references, and legacy migration edge cases; regression checks cover the corrections.

## Verification

- Full Python suite: **359 passed**, one existing Starlette/httpx deprecation warning, 448.46 seconds.
- Frontend: **37 passed**; TypeScript type checking passed.
- `ruff check src tests` and `git diff --check` passed.
- Actual temporary HTTP server: local health 200, foreign Host 400, foreign write Origin 403; server stopped afterward.
- Migration CLI: disposable source copied successfully, destination scope and archive verified, source unchanged, original SQLite backup present.
- Final source verification used `python -m pytest -o addopts='' -q --durations=5` with temporary libraries on D:.

## Activation limits

The live library and running UI/HUD were left unchanged. A legacy library with
incompatible scope keys needs the [offline migration](../operations/comparability-migration.md)
before grouped operations can resume; the recovery dashboard provides the command.
Ambiguous histories require reviewed context instead of a guessed remap.

Openplanet's native plugin additionally needs an in-game compile and finish check;
Python and static plugin tests do not replace that check.
