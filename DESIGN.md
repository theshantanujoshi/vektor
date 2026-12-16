---
name: Vektor
description: Local lap analysis with a light review workspace and dark driving instruments.
colors:
  accent: "#204bc6"
  accent-hover: "#173eae"
  accent-active: "#3443c4"
  accent-tint: "#eaf0ff"
  accent-border: "#ccd4fb"
  bg-canvas: "#f5f6f7"
  bg-surface: "#ffffff"
  bg-subtle: "#f2f4f7"
  border-subtle: "#e4e7ec"
  border-strong: "#d0d5dd"
  text-primary: "#0f172a"
  text-secondary: "#475467"
  text-muted: "#606b7d"
  hud-panel: "#121212"
  hud-border: "#525250"
  hud-accent: "#f5f5f2"
  hud-text: "#f8fafc"
  hud-muted: "#dcdcd7"
  hud-gain: "#34d399"
  hud-loss: "#fb7185"
typography:
  body:
    fontFamily: '"Geist", "SF Pro Text", -apple-system, BlinkMacSystemFont, "Segoe UI", "Helvetica Neue", sans-serif'
    lineHeight: 1.5
  title:
    fontFamily: '"Barlow Semi Condensed", "Arial Narrow", sans-serif'
    fontSize: "clamp(26px, 3vw, 38px)"
    fontWeight: 600
    lineHeight: 1.05
  timing:
    fontFamily: '"Barlow Semi Condensed", "Arial Narrow", sans-serif'
    fontSize: "clamp(52px, 6vw, 86px)"
    fontWeight: 600
    lineHeight: 0.98
    letterSpacing: "-0.035em"
  numeric:
    fontFamily: '"JetBrains Mono", "SFMono-Regular", ui-monospace, Menlo, Consolas, monospace'
    fontSize: "13px"
    fontWeight: 600
  label:
    fontSize: "11px"
    fontWeight: 500
    lineHeight: 1.3
rounded:
  chip: "6px"
  control: "8px"
  card: "6px"
  panel: "14px"
spacing:
  "1": "4px"
  "2": "8px"
  "3": "12px"
  "4": "16px"
  "5": "20px"
  "6": "24px"
  "8": "32px"
  "10": "40px"
components:
  button-primary:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.bg-surface}"
    rounded: "{rounded.control}"
    padding: "0 14px"
  button-secondary:
    backgroundColor: "{colors.bg-surface}"
    textColor: "{colors.text-primary}"
    rounded: "{rounded.control}"
    padding: "0 12px"
  input:
    backgroundColor: "{colors.bg-surface}"
    textColor: "{colors.text-primary}"
    rounded: "{rounded.control}"
    padding: "0 10px"
  card:
    backgroundColor: "{colors.bg-surface}"
    rounded: "{rounded.card}"
---

# Design System: Vektor

## Overview

Vektor's established world is a light cobalt lap-review workspace paired with a dark driving instrument strip. This record describes the existing implementation and its narrow HUD/reference-control extension; it does not introduce a new identity. There is no approved visual comp for this addition: built code and captured output are the visual evidence.

**Key Characteristics:**
- Measurements lead; explanatory labels remain quieter.
- Cobalt connects actions and instrumentation across distinct light and dark scenes.
- Stable reading order and explicit state text reduce ambiguity.

Evidence: `frontend/src/index.css`, `RunReferenceAction.tsx`, `RunIntakeBar.tsx`, `src/vektor/overlay/hud_window.py`, and `plugins/openplanet_vektor/overlay.as`. Captures in `D:/tmp/vektor-horizontal-hud-20261213/` include `hud-coaching.png`, `hud-reference.png`, `hud-prestart.png`, `reference-1440.png`, and `reference-390.png`. Native Openplanet compilation and rendering remain unverified; source parity is not runtime proof.

## Colors

### Primary

Cobalt marks web actions, selected reference state, focus, and comparison emphasis. The HUD uses the supplied graffiti photograph with a 72% black scrim and neutral white measurements. Its photo treatment does not replace web accent tokens.

### Neutral

The canvas, white surfaces, subtle wells, and borders separate dense review information. Dark text carries primary content; secondary and muted text support it. The HUD reverses this relationship with pale text and muted blue-grey labels on a dark panel.

**The Signed Pace Rule.** Negative delta means time gained. The HUD pairs gain/loss color with a signed value and an ahead/behind label; color alone does not communicate the result.

## Typography

Web body and controls use the existing sans stack. Barlow Semi Condensed gives lap headings and finish times a compact, numeric hierarchy; mono text supports technical values. Timing figures use tabular numerals.

Win32 uses Bahnschrift for pace (30px) and speed (20px), with Segoe UI labels (12–14px). Openplanet explicitly enlarges pace (30) and speed (24) through its font-size API. These are platform-specific implementations, not a shared CSS scale.

**The Measurement First Rule.** Pace/lap time and speed remain visibly larger than their labels. Preserve units and signs.

## Layout

The HUD is a long horizontal bar at the top centre. Its five zones read track/mode, pace or lap time, speed, signed line position, then coaching/feedback. Zone proportions are 21/19/12/17/31. Win32 defaults to 1000×104; Openplanet uses a five-column table, a 112-unit height, and a width capped at 1000 with 48 units of screen allowance. Native positioning accounts for `UI::GetScale()`.

The web review header places reference selection beside capture import. Actions wrap with 8px gaps, status text stays with its reference action, and the action wrapper caps at 300px. Result content wraps; below 640px the result spacing tightens and segment review can occupy the full row. The observed 390px capture stacks actions while keeping finish time and track context legible.

## Elevation & Depth

Review cards are flat white surfaces with subtle borders and no card shadow. Popovers use the existing soft two-layer shadow. Active tabs use a small shadow; fields use a cobalt focus ring. The Win32 HUD uses the photograph, a neutral border and vertical dividers. There is no cobalt top edge or drop shadow. State transitions use the existing short easing; reduced-motion preferences remove displacement and shorten animation.

## Shapes

Controls use gentle corners; cards and chips are slightly squarer. The HUD's rectangular strip and internal vertical dividers support a single horizontal reading axis. Keep the existing shape differences between workspace controls and driving instruments.

## Components

### Reference action

Uses the secondary button beside import. The active reference state receives a cobalt tint and border. Text changes between **Set as reference**, **Saving reference…**, and **Remove reference**; `aria-pressed` communicates selection. Saving, excluded and deleting states disable the control. Success/error feedback remains adjacent to the action.

### Buttons, fields, chips and tabs

Primary buttons use cobalt; secondary buttons use white and a strong border; ghost buttons use a transparent resting surface. Buttons and fields have a 34px minimum height in their default size. Fields shift to cobalt on focus with a tinted ring. Chips use compact semantic treatments. Tabs sit in a subtle group with a white selected surface. Focus-visible controls receive the existing 2px cobalt outline with 2px offset.

### Driving instruments

The background is a centre cover crop of `alp-ancel-WKQt_X-SKFI-unsplash.jpg`, supplied by the user (Alp Ancel / Unsplash). Both renderers bundle the same 1000 ? 104 PNG strip with provenance metadata. A 72% black scrim keeps white text legible. Win32 decodes and caches the background once; Openplanet loads one small texture. Keep photo decoding outside the paint and telemetry loops.

The line-position rail has a fixed centre tick and a moving marker; it is not a progress bar. Signed metres appear below it. Without a usable reference, the HUD explains why line/pace comparison is unavailable. Ready, recording, cue and feedback text occupy the same zones. Desktop recording failures state **Recording paused** and a recovery hint rather than implying a completed recording.

## Do's and Don'ts

### Do:
- **Do** preserve the five-zone HUD reading order and dominant pace/speed figures.
- **Do** retain the centred zero tick, moving marker and signed line measurement.
- **Do** keep reference-action status visible and attached to its control when the header wraps.
- **Do** preserve the light cobalt review workspace and photo-backed driving scene.

### Don't:
- **Don't** use a filled progress bar to represent signed lateral position.
- **Don't** imply a reference comparison when no usable reference exists.
- **Don't** treat desktop screenshots as evidence that the native Openplanet HUD has compiled or rendered.

The incumbent eyebrow helper is deliberately not canonized as a reusable design rule. This record also does not generalize one-off result sizing or the HUD's task-specific dimensions into every product surface.
