<!--
Sync Impact Report
Version change: 1.0.0 → 1.1.0 (MINOR: overlay location and packaging rules materially changed)
Modified principles:
  I. Separate UI Overlay, Upstream Core Untouched: overlay location moved from "repo root
     beside tcms_settings_dir/" to plugins/lumin8_*; packaging via plugins/pyproject.toml
  II. Extend Through Django/Kiwi Extension Points: item 1 names the settings glue source
     (plugins/tcms_settings_dir/lumin8_*.py) and its runtime target (stock tcms_settings_dir)
Modified sections: Technical Constraints (settings location; repo-root tcms_settings_dir/
  stays pure upstream; Docker installs plugins/)
Added sections: none
Removed sections: none
Templates:
  ✅ .specify/templates/plan-template.md (Constitution Check: overlay under plugins/lumin8_*)
  ✅ .specify/templates/spec-template.md (no change needed)
  ✅ .specify/templates/tasks-template.md (no change needed)
  ✅ specs/001-azure-blob-storage/plan.md (Structure Decision already records the move)
Follow-up TODOs: none.
-->
# Kiwi TCMS Lumin8 UI Constitution

## Core Principles

### I. Separate UI Overlay, Upstream Core Untouched (NON-NEGOTIABLE)
All new UI work MUST live in a separate overlay layer outside the upstream Kiwi TCMS
packages (`tcms/*`). Every customisation lives under `plugins/` at repo root and is
named with a `lumin8_` prefix: each overlay is a standalone Django app in
`plugins/lumin8_<name>/` (e.g. `lumin8_ui`, `lumin8_storage`) holding its own templates,
static assets, views, URLs and tests; other overlay files follow the same prefix (e.g.
`plugins/lumin8_kiwitcms.Dockerfile`). All overlay apps are packaged by
`plugins/pyproject.toml` and installed with `pip install -e plugins`. Files under `tcms/`
MUST NOT be edited unless no extension mechanism can achieve the goal; any such edit
MUST be minimal (smallest possible diff), recorded in the plan's Complexity Tracking
table, and isolated in its own commit.
Rationale: upstream merges (e.g. releases like v17.x) must stay cheap and conflict-free.

### II. Extend Through Django/Kiwi Extension Points
The overlay MUST integrate via existing mechanisms only, in this order of preference:
1. `tcms_settings_dir/` settings overrides (INSTALLED_APPS, TEMPLATES DIRS,
   STATICFILES_DIRS, MENU_ITEMS, context processors, middleware). Their source lives in
   `plugins/tcms_settings_dir/lumin8_*.py`; the image copies them into the stock
   `tcms_settings_dir` package.
2. Template override by directory precedence (overlay template dir listed before
   `tcms/templates`) and `{% extends %}` of upstream templates rather than copying them.
3. The `kiwitcms.plugins` entry point (auto-adds app and mounts `^<name>/` URLs).
4. Overlay URL routes and views that call upstream models/RPC; never re-implement
   upstream business logic.
Monkey-patching upstream code is forbidden.

### III. Theme-Driven Design System
Visual identity MUST come from a single theme layer: CSS custom properties (design
tokens for colour, type, spacing, radius, elevation) defined in one overlay stylesheet.
Components MUST consume tokens, never hard-coded values. Theme MUST be switchable or
removable by dropping the overlay app from INSTALLED_APPS, restoring stock Kiwi UI.
Rationale: the UI must fit the owner's theme and be changeable in one place.

### IV. UX-First Screens, Dashboard Included
New screens (starting with the dashboard) MUST be designed for task flow: key metrics
and next actions visible without navigation, consistent layout, responsive, keyboard
accessible, WCAG AA contrast, clear empty/loading/error states. Each spec MUST state
the user journey and measurable UX acceptance criteria. Dashboard data MUST come from
existing models, JSON-RPC, or read-only queries; the overlay MUST NOT alter upstream
schema or data semantics.

### V. Reversibility and Test Coverage
The overlay MUST be removable without data loss or migrations on upstream tables. Any
overlay-owned model MUST live in the overlay app with its own migrations. New views
and template logic MUST have tests in the overlay's own tests directory; upstream tests
MUST still pass unchanged. Lint (`kiwi_lint`, eslint for JS) MUST pass on overlay code.

## Technical Constraints

- Stack follows upstream: Django, Django templates, PatternFly/webpack assets in
  `tcms/`. Overlay assets MUST be built or served without modifying
  `tcms/webpack.config.js` or `tcms/package.json`; use overlay-local static files or a
  separate build config. New frontend dependencies need justification in the plan.
- No changes to upstream RPC contracts, models, migrations, or permissions model.
- Overlay settings live in `plugins/tcms_settings_dir/lumin8_*.py` (copied into the stock
  `tcms_settings_dir` package at runtime), never in `tcms/settings/`. Secrets come from
  environment variables or secret files, never from the repository. The repo-root
  `tcms_settings_dir/` stays exactly as upstream ships it.
- Docker/helm changes limited to mounting or installing `plugins/` (see
  `plugins/lumin8_kiwitcms.Dockerfile`).

## Development Workflow

- Every plan MUST pass the Constitution Check: (a) list of overlay files added,
  (b) list of `tcms/` files touched (target: zero), each justified, (c) extension
  point used per Principle II, (d) theme tokens used per Principle III.
- Upstream-touching edits go in separate commits for easy rebase/revert.
- Before merging, verify stock UI still renders with overlay disabled.
- Reviews MUST reject unjustified diffs under `tcms/`.

## Governance

This constitution supersedes other practices for this repository. Amendments require a
written change with rationale, an updated Sync Impact Report, and a version bump:
MAJOR for removing/redefining a principle, MINOR for adding or materially expanding
one, PATCH for wording clarifications. All plans and PRs MUST verify compliance;
complexity or `tcms/` edits MUST be justified in Complexity Tracking. Runtime guidance
lives in `CLAUDE.md` and the current feature plan.

**Version**: 1.1.0 | **Ratified**: 2026-12-11 | **Last Amended**: 2026-12-11
