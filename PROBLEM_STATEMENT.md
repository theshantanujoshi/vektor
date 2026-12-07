# What Vektor measures

A slow straight can begin with an error in the corner before it. The split time shows where a gap accumulated. It takes the preceding speed trace, inputs, incidents and exit speed to explain how much of that gap the driver carried into the straight.

Vektor turns that comparison into a practice question. On comparable laps, did the driver change the targeted behavior, and was the change followed by a meaningful gain in the affected segment?

## From a lap to a testable drill

1. **Find comparable evidence.** Vektor groups lap recordings by game, category, ruleset, map, patch and timing method. A player can compare against several reference lines. A different line within the estimated track corridor can be valid.
2. **Locate the deficit.** Vektor aligns samples by distance, estimates where the time loss began, and ranks explanations such as braking, line choice or an upstream speed deficit. The report includes time bounds and alternative factors. These are inferences from telemetry.
3. **Test the explanation.** A hypothesis identifies a segment, a measurable input or outcome, and a drill. Follow-up verification checks adherence, segment gain relative to baseline noise, and exit speed. A faster lap on its own cannot establish which change helped.
4. **Keep track of attempts.** Practice sessions group runs for one player and comparison context. Captured laps remain visible even when they are ineligible for a personal best. A cohort collects evidence for a specific hypothesis across attempts. [Practice lifecycle](docs/technical/practice-lifecycle.md)

## Scope

The current adapter targets Trackmania (2020) single-player time trials. The engine takes sampled vehicle telemetry as input. Other games, video analysis and binary replay frame decoding are outside its implemented scope. The HUD gives feedback while driving. The operator starts verification after the run. [Capture formats](docs/telemetry_format.md) · [Analytical pipeline](docs/technical/pipeline-and-verification.md)

The run library, practice state and derived evidence are local. Public benchmark artifacts carry a policy that disables ML training. Optional narration phrases an existing analysis and is validated against its evidence. Selecting a remote narrator changes where its request payload goes. [Data layout and narrator settings](docs/operations/configuration-and-data-layout.md)
