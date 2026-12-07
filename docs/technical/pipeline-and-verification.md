# How Vektor explains and verifies a time loss

Analysis compares a player lap with reference laps from the same comparison group. Verification uses the player's own baseline and follow-ups to test a change. A reference time helps identify a drill. The player's baseline determines whether the drill produced a measurable gain. [Pipeline](../../src/vektor/pipeline.py)

## Align the lap and locate the loss

The alignment code projects observations onto distance along a track corridor. It stores reference lines separately so an alternate line inside the corridor can be compared on its own merits. Segment outcomes include elapsed time, entry and exit speed, path length and incidents. [Track geometry](../../src/vektor/alignment/track_geometry.py) · [Spatial alignment](../../src/vektor/alignment/spatial.py)

The attribution engine estimates the onset of a deficit and how much entered the segment as a speed loss from upstream. It reports a primary factor, alternatives, low/median/high deficit estimates in milliseconds and the supporting measurements. The hypothesis generator turns selected factors into drills with measurable targets, baseline run IDs and a track snapshot. [Attribution](../../src/vektor/attribution) · [Hypothesis generator](../../src/vektor/hypothesis/loop.py) · [Report composer](../../src/vektor/coaching/composer.py)

## Interpret a verdict

The evaluator checks the targeted segment. It uses valid baseline outcomes when available and falls back to the available baseline outcomes for that segment if all are invalid. A follow-up counts as adherent when its segment is valid and it satisfies all target predicates. The observed gain is the baseline median segment time minus the median time of adherent follow-ups. With at least three baseline observations the noise estimate uses baseline variation and a Student's *t* critical value. With fewer, the default noise margin is the larger of 40 ms and 1.5% of baseline segment time. The required gain is the larger of that noise margin and the practical threshold (at least 25 ms or 0.5% of segment time, whichever is greater). [Evaluator](../../src/vektor/hypothesis/loop.py)

| Verdict with default settings | Condition |
| --- | --- |
| `supported` | At least two adherent follow-ups, gain strictly above the threshold, and median exit speed within 1 km/h of baseline or faster. |
| `refuted` | At least three adherent follow-ups and zero or negative median gain. |
| `not_executed` | Fewer than two adherent follow-ups, except for the all-invalid case below. |
| `inconclusive` | At least two invalid follow-ups and no valid follow-ups, or enough adherent attempts to evaluate but insufficient evidence for support or refutation. |

The staged route selects its follow-ups under the lifecycle lock and keeps that lock through the cohort checkpoint and verdict commit. The evaluation summary records the counts, observed gain, threshold, noise source and exit-speed check. Explicit verification accepts run IDs. Staged verification obtains the eligible IDs from a hypothesis cohort. Before writing a verdict, the pipeline rechecks eligibility and the underlying evidence under the lifecycle lock. Deleting evidence later can invalidate a verdict. [Practice lifecycle](practice-lifecycle.md) · [Run store](../../src/vektor/storage/store.py)

## Feedback during and after a run

The HUD compiles a map- and ruleset-scoped brief with up to three cues. The state machine uses distance, speed and supported predicates to display feedback during a lap. Recorded HUD preview replays stored telemetry through that machinery. A cue flash does not write a hypothesis verdict. [Overlay compiler and runtime](../../src/vektor/overlay)

When requested, the narrator queues a debrief or verification explanation from the stored evidence. Its worker calls an OpenAI-compatible endpoint and validates the response against IDs, numbers and verdicts. An unsuccessful grounding check can trigger one repair attempt followed by a fallback. The watcher and brief compiler perform their own work without generating narration. [Narrator](../../src/vektor/narrator) · [Endpoint settings](../operations/configuration-and-data-layout.md)
