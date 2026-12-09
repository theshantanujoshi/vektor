# Vektor UI overhaul

Planning draft for the M4 workstation and its companion driving HUD. The recommended first design study is the moment a driver opens a finished lap. The implementation order can change if drivers spend more time following an open session.

## What makes today's screens feel generic

| Observed in the existing UI | Consequence | Proposed change |
| --- | --- | --- |
| In the saved desktop Overview, a map UID is the largest type, the finish time sits among frame counts, and “Seed M1 baseline suite” is the strongest button. | A driver who just finished a lap has to search for the result. | Lead with the finish time, map and reference. Put sample data in the first-run flow and the intake menu. Keep the full identifiers available for search and copying. |
| The delta trace and track corridor sit inside separately titled cards with their own legends and inset frames. They already respond to the same segment selection. | The driver has to piece together two views of the same corner. | Compose one comparison view with a shared selection. Put the selected segment name on the route and at the matching distance on the trace. Keep axes and units local to the plot they describe. |
| The M4 mobile Practice screen opens with run-analysis controls, then track selectors and session forms. Recorded times are farther down. | Someone checking whether a lap saved encounters setup before evidence. | Give Practice its own heading, active session and chronological run list. Put session editing and run management beside the records they affect. |
| An empty progression report currently says “No practice runs for this player and track.” A session can contain finished laps that are ineligible for progression. | A driver can mistake a valid exclusion for a recording failure. | Show captured laps and eligible results separately. Use a specific reason only when the available record supports it. |

## Proposed visual direction

Use a race timing sheet as the reference for reading order. At the top of a lap review the eye should find the finish time, what it was measured against, and where the two runs diverged. A reference-free lap still deserves a complete, readable result.

- **Type and numbers.** Try Barlow Semi Condensed Medium for finish times and short section titles, with the existing UI sans for instructions and controls. Use upright tabular digits and align decimal points down the run list. Display milliseconds consistently. Test locally available or bundled fonts offline before choosing the pair.
- **Surface and color.** Keep the light canvas and cobalt selection from the existing brief. Use one continuous plotting area, a quiet reference trace and a distinct player trace. Direct labels and line patterns should identify both in grayscale. Reserve the strongest contrast for the selected lap and its comparison.
- **Navigation and copy.** Use headings a driver would say aloud, such as “This lap,” “Compared with,” and “Next attempt.” Keep technical terms where they identify the evidence. Label first-run actions “Import a capture” and “Try sample runs.” Put watcher and narrator configuration within reach of their actual status.
- **In the car.** Carry timing precision and gain/loss conventions into the HUD. Use a compact, opaque-enough backing, a stable pace value and one short cue. Test it over bright and dark track scenes. Test presentation against existing cue, recovery and auto-hide states.

## Work sequence

| Stage | Deliverable | Decision or acceptance check |
| --- | --- | --- |
| 1. Compare two compositions | Show the same populated run as a timing sheet and as a map-led corner review. Use the same data, type size and viewport for both. Include a reference-free lap and a narrow screen. | Ask a driver to find their time, name the comparison, and point to the segment to revisit. Pick the composition that makes those answers easiest to find. |
| 2. Build the run review | Revise the shell and run selector, then coordinate the map, telemetry and segment scorecards. Put the relevant attribution and its evidence at the selected segment. Expose the existing hypothesis and optional narration from there. | Choosing a segment with mouse, touch or keyboard updates the same views. A missing reference, pending analysis or unavailable narrator each has a distinct state. Verify selection survives opening and closing details. |
| 3. Rework Practice | Open on the session and its laps. Put progression alongside the list on desktop and immediately after it on mobile. Group cohort staging and verification around the hypothesis being tested. Keep exclusion, restore and staged deletion distinct. | Use the recorded pair of 20.364 s and 20.315 s to demonstrate two saved laps and zero eligible personal-best results. Use the existing eligible fixture to show progression with a best time. Exercise exclusion, restore and deletion confirmation on scratch data. |
| 4. Reconcile preview, HUD and utility panels | Apply the agreed hierarchy to HUD preview, watcher, narrator settings and history. Check the proposed native HUD treatment against the existing plugin freeze before scheduling native edits. | Recorded preview and live driving are clearly labeled. Check the cue while driving, after a respawn, at finish and when disconnected. Measure HUD frame cost against the current version on the same replay and machine. |
| 5. Verify and hand off | Compare before and after at 1440×900, 1280×800, 1024×768 and 390×844. Run frontend tests, typecheck and production build. Save representative screenshots and task results. | Check long IDs, an empty library, two ineligible finishes, many runs, missing references, offline services, keyboard focus and 200% zoom. Check text contrast, controls and chart marks. Scope horizontal scrolling to the data region that needs it. |

The first implementation slice belongs in the existing React shell, run selector, corridor map, telemetry charts and shared stylesheet. Practice can follow independently once the lap-row format is settled. The visual changes can use existing projection, session and progression responses. Any need for additional evidence should be recorded against the specific screen before expanding API scope.

## Evidence

- [Previous visual brief](../ui-overhaul.md)
- [Desktop Overview capture](../.ui-audit/final-1440x900.png)
- [Existing HUD cue capture](../.ui-audit/ov-native-03-segment-cue.png)
- [M4 acceptance and mobile Practice evidence](M4_RUNTIME_ACCEPTANCE.md)
