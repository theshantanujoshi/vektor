# Vektor UI overhaul

This design brief describes the workstation before the lap-review and Practice changes. The shipped web app exposes the lap timing sheet, linked map and telemetry, Practice sessions and the recorded HUD preview. Native HUD rendering is covered separately by the existing runtime records. [Current workstation](technical/api-and-frontend.md) · [M4 verification](M4_RUNTIME_ACCEPTANCE.md)

## Findings from the earlier workstation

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

## Verification record

Lap review uses the selected map-first layout. The summary shows the finish time, comparison line and corner to revisit. The track map follows, with the synchronized telemetry traces below it. The no-reference capture keeps its finish time and shows how to add a comparison.

The follow-up audit compared the prior bundle with the updated workstation at 1440×900, 1280×800, 1024×768 and 390×844. Chrome at 200% browser zoom showed no page-width overflow in either Lap review or Practice. Mouse, touch and keyboard segment selection updated the linked visuals, and opening and closing capture details preserved the selection. The mobile drawer moves focus inside on open and returns it on Escape. Automated accessibility scans of the desktop and mobile lap review and mobile Practice found no violations after the contrast adjustments. The tested 390 px library held 79 entries, including long IDs, and kept scrolling within the library.

The Practice audit displayed both recorded finishes, 20.364 s and 20.315 s, with their inferred-impact eligibility reasons. A separate eligible sample contributed to personal-best progression, disappeared after exclusion, and returned after restoration. Confirmed deletion of that scratch run produced an active tombstone. The browser also exercised the empty library, no-reference lap, pending analysis, offline narrator and recorded HUD preview.

At the earlier audit, the native overlay source matched its frozen baseline. The Win32 HUD replay checked nine states and rendered the same cue on controlled bright and dark backdrops. On the same machine, 120 paints per version took a median of 1.99 ms at the baseline and 2.16 ms at that revision. These measurements time Win32 HUD painting on replay. The [M4 runtime record](M4_RUNTIME_ACCEPTANCE.md) contains the earlier live capture and recorded HUD checks.

The December 11 refinement follows the driver's selected compact dark panel with cobalt accents. The Windows HUD leads with lap time or pace against the reference, keeps speed beside it and reserves one message area for a cue or feedback. Lap selectors show finish times and recording dates. Reference and segment names use readable labels, while stored identifiers remain available in capture details. When a capture supplies its map UID as its name, the interface shows “Trackmania map.” The native Openplanet renderer uses the same terminology and palette. Nine Win32 replay states and desktop/mobile browser workflows were checked. Live in-game verification of this refinement remains outstanding.
