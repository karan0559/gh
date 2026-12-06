# UI brief: InsightPilot frontend redesign

The current workspace uses a dedicated analysis rail, a dataset panel, and a period chart linked to its source query.
The original redesign commit preserves the 24 Nov screenshots. [Current workspace](screenshots/workspace.png) ·
[Current result](screenshots/answer.png)

*Written 24 Nov 2026 after the Phase 0 audit. The redesign covered the workspace frontend in `ui/`.* [Before and after screenshots](https://github.com/karan0559/gh/tree/36ff05ab3630e0c4da26b993674085535c416fcf/docs/screenshots/redesign)

## Users and the primary task

- **Primary user:** an operations or analytics manager investigating a delivery problem.
- **Secondary:** a technical reviewer checking how the answer was produced.
- **Primary task:** ask a question, read an answer they can trust, check where each number came from, and decide on any action it proposes.

**The three most important things on screen, in order:**
1. **The answer and its verification status:** verified, held for review, blocked, or no data.
2. **The evidence behind each claim:** which tool, which periods and groups, the rows and the SQL.
3. **The decision, when one is needed:** what will be sent, to whom, and the approve, edit or reject controls.

## Information architecture

```
┌──────────────────────────────────────────────────────────────────────────┐
│ InsightPilot · Delivery operations       status · role · LLM on/off · theme│  top bar, 48px
├──────────────┬───────────────────────────────────────────────────────────┤
│ Ask          │ [question box ........................................ Ask] │
│ Approvals (1)│                                                           │
│ Audit log    │ Question (h1)                                             │
│              │ ┌ status banner: Verified / Held for review / Blocked ┐   │
│ Recent       │ Answer summary                                            │
│  questions   │ Assumptions (when any)                                    │
│              │ Proposed action (approval card, when any)                 │
│ Data scope   │ [Findings] [Steps] [Queries]                              │
│ + attribution│ 1  claim ............................ Evidence: label  ▸  │
│              │    (expands inline: result table, SQL, parameters)        │
└──────────────┴───────────────────────────────────────────────────────────┘
```

- **Left navigation (220px):** the three views, the recent questions of this session, the data scope and attribution.
- **Example questions** move to the empty state of the Ask view, as a plain grouped list. There is no hero section.
- **Evidence opens inline** under the claim it supports, so the claim and its proof are read together. That replaces the side drawer, which hid the answer.
- **Progress** is a vertical step list. Each step has a text state: Waiting, Running, Done, Failed or Retried. Each tool call is a sub-row. There is no spinner.
- **At 720px or narrower:** the navigation becomes a row of tabs under the top bar, recent questions move to the end of the page, and tables scroll sideways inside their own container.

## Design tokens (one place: `:root` in `ui/app.css`)

| Token group | Values |
|---|---|
| Neutrals | `--n-0` #ffffff, `--n-50` #f6f7f9 (page), `--n-100` #eef0f3 (subtle fill), `--n-200` #dfe3e8 (dividers), `--n-400` #8a94a3 (control borders, 3:1), `--n-600` #57606d (secondary text), `--n-800` #2b3038, `--n-900` #17191d (text) |
| Accent (one) | `--accent` #1f5aa6 (primary buttons, links, focus, selected nav); `--accent-weak` #e8eff9 |
| Status (only for status) | success #1a7341 on #e6f4ec; warning and pending approval #8a5a00 on #fbf1dc; danger #b3261e on #fbe9e7; info is neutral |
| Spacing | a 4px scale: 4, 8, 12, 16, 24, 32 |
| Type | system stack (`system-ui, "Segoe UI", Roboto, …`); mono `ui-monospace, Consolas, …`. Sizes: 12 (labels, table headers), 14 (body, tables), 16 (answer), 20 (page title). Weights 400 and 600 |
| Radius | 4px for controls and panels, 2px for badges |
| Shadow | none, except the key dialog |
| Numbers | `font-variant-numeric: tabular-nums`; right-aligned in tables; the unit is in the column header or after the value |

**Dark mode** is kept, because it costs little: the same tokens redefined under `[data-theme="dark"]`. Light is the default.

## Components (in `ui/app.js`, as small functions)

- **Basics:** `button`, `badge`, `alertBox`, `field`, `dataTable` (inside a focusable, named `tableWrap`).
- **Evidence:**
  - `evidenceToggle` and `evidencePanel`: a plain-language label such as "Late-delivery rate · Q4 2017 vs Q1 2018"; a result table with units; the SQL and the parameter values it ran with.
- **Progress and answer:**
  - `stepItem`, used for live progress (`renderProgress`) and for the finished run's Steps tab (`renderSteps`).
  - `renderBanners`: the verification status in plain language, built from the verify step's real counts and problems.
- **Approvals:**
  - `approvalCard`: what will happen and to whom, the exact content, the policy result, a link to the answer it came from, and the controls.
  - Approve asks for confirmation. Approve is disabled while the policy refuses the recipients, until they are edited.
  - Afterwards the card shows who decided and when, and the message ID.
- **Key dialog:** an accessible `<dialog>` for API keys, replacing `window.prompt`.

## States designed

Each state is listed with where its data comes from.
- **Before any question:** empty, with examples.
- **While a run is going:**
  - Waiting in the LLM queue (`queue_position`).
  - Running (the trace).
- **Answers:**
  - Answered and verified.
  - Held for human review (`needs_human_review`, plus the verify step's problems).
  - Partial: some tool calls failed, so a warning lists them by error code.
  - LLM unavailable, so the fixed plan answered (from the trace's fallback notes, covering quota and rate limits).
- **Answers without data:** blocked, no data, needs clarification, undefined term.
- **Approvals:** pending, approved, edited, rejected, failed.
- **Request errors:**
  - Server unreachable, with a retry and `/health` polling.
  - HTTP 429 rate limit.
  - Missing database (503).
  - Run error.
  - Rejected key.
- **Lists:** loading and empty states for Approvals and the Audit log.

## Accessibility targets

- **Contrast:** WCAG AA. Text at least 4.5:1; control borders and focus rings at least 3:1.
- **Focus:** a visible ring (2px accent, 2px offset) on every interactive element.
- **Keyboard:** everything works from it. Tabs follow the ARIA tab pattern, with arrow keys.
- **Labels:** every input has a `<label>`.
- **Meaning is never colour alone:** each status has a text label.
- **Screen readers:** progress and status are announced through an `aria-live` region.

## Avoided

Gradients, glass, glow, purple accents, emoji or symbol icons, a hero section, a card and shadow on everything, decorative animation, and invented content. Every screenshot uses the app's own API on the real Olist data.

## Dependencies

- **Runtime:** none. The UI stays three files with no build step.
- **Development only, for the Phase 3 checks:**
  - `playwright`, driving the installed Chrome (`channel="chrome"`), so no browser download is needed;
  - `axe-playwright-python`, which bundles axe-core, for the accessibility check.

  Both go in `requirements-dev.txt` and are never shipped.

## Results (Phase 3, measured 24 Nov 2026)

- **Screens rendered:** 41, all against a fresh local server on the real Olist data with the fixed plan, using Playwright and the installed Chrome. That is 20 screens at 1440px, 20 at 390px, and the server-down state. The script also captured an HTTP 429 screen when it hit the server's own run limit (10 a minute), so that state is real too.
- **axe-core:** run on 37 of the 41 screens (four mid-action shots were skipped). The first run found 4 rule violations; all were fixed, and the final run had 0:
  - `empty-table-header`;
  - `scrollable-region-focusable` on the 390px tables;
  - `heading-order`;
  - `landmark-unique`.
- **Horizontal page scroll:** none at 390px. Wide tables scroll inside their own focusable container.
- **Console errors:** 0 on every screen.
- **Smoke test:** `tests/test_ui_smoke.py` runs in a real browser on the fixture data: ask, see the steps, open evidence with its SQL, approve with confirmation, read the audit log. It also runs axe with the WCAG A and AA tags on two screens.

**Bundle size** (bytes, raw and gzip -9; before is the committed version):

| File | Before | After |
|---|---|---|
| index.html | 7,868 (2,616) | 7,593 (2,354) |
| app.css | 22,572 (4,942) | 18,384 (4,077) |
| app.js | 40,172 (11,588) | 61,662 (17,470) |
| **Total** | **80,612 (19,146)** | **87,639 (23,901)** |

The script grew by 5.9 KB gzipped. That covers the inline evidence tables with units, the step list, the approval card with its confirmation, the key dialog, and the server-down and error states.

**Known limits:**
- axe finds only machine-checkable problems. It does not replace a screen-reader pass, which was not done.
- Times are shown in UTC. Request IDs use the server's local date, so they can differ by a day.
- At 390px the theme button wraps onto a second row of the top bar.
