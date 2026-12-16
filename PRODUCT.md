# Vektor

Vektor is a local Trackmania performance analysis application. It records telemetry,
groups laps by track and comparable conditions, compares player laps with reference
lines, and presents measured time losses and practice hypotheses. Optional local
model explanations interpret deterministic results. The model is not the source of
the measurements.

The main workflow is to record or import a lap, review its finish time and track
map, select a reference for that track and ruleset, analyze differences, then
revisit a corner in practice. The application remains useful without a local LLM.

## Established interface direction

The web workspace uses light surfaces and Vektor's cobalt accent. The driving HUD
uses the user-provided graffiti photograph with a 72% black readability scrim,
mostly white measurements, and minimal distraction over the track. Preserve these distinct use scenes.

The HUD is a long horizontal bar at the top centre. Its fixed reading order is
track and mode, pace or lap time, speed, signed line position, then coaching or
feedback. Pace and speed must stand out from their labels. Line position uses a
centred rail with a zero tick and moving marker. Ready, recording, reference-free,
reference-active, feedback and recording-error states must be truthful.

Lap review exposes **Set as reference** and **Remove reference** beside the import
action. Saving refreshes the library and comparison data. The control shows saving,
success and error states and is disabled for excluded or deleting runs.

## Data and runtime boundaries

Capture and analysis remain local. Track names are presentation metadata; stable
track identity determines comparability. Preserve raw identifiers in capture
details rather than displaying them as primary labels.

`VEKTOR_HOME` selects the library and `VEKTOR_CAPTURE_DIR` selects the DataSender
capture and automatic watcher root. A failed recording write must not publish a
completed capture. Retain the partial file and report that recording is paused.
