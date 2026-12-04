# Activity requirements report - design

## Goal

Given a target rate for an ROI, report the specific activity each component
would need, per configured source, to produce exactly that rate. This is the
inverse of the bill of materials. It must work for components that have no
assay values.

## Decisions (agreed with the user)

- Sources are **virtual**: computed in memory per request and identically for
  every leaf component evaluated. Existing assays and SourceTerms are ignored.
  Nothing is persisted and the terms cache is not used.
- The target is **per-component**: each row answers "what activity would this
  component alone need to hit the target". No subtree sums, no budget shares.
- The set of sources lives in **version settings** as a list of entries. They
  are not EmissionSpecs, so no new `SourceCategory` is added (`target` already
  exists as a category and means something else).
- The target ROI and rate are entered **on the report page** (query params, so
  links are shareable). Nothing about the target is saved in the version.
- Naming: report = "Activity requirements"; settings entries = "requirement
  sources"; result = "required specific activity".

## Settings

New embedded list on `VersionSettings` (`models/settings.py`), e.g.
`requirement_sources`. Each entry:

- `name`: the source name matched against `HitEfficiency.source` (optionally
  picked from an existing EmissionSpec's sources in the UI).
- `multiplier`: a `Multiplier`. `mass` is bulk. The surface variants are
  surface. It fixes the activity unit and the HE `norm` that must match.
- `location_mode` and `location`: optional override, same replace / prefix /
  suffix semantics as `ComponentSpec.location`. For example a surface entry
  uses suffix `Surface`.

Wiring follows the existing settings pattern: `SETTINGS_FORM_FIELDS` and a
fieldset in `edit_settings.html`, `SETTINGS_FIELDS` in `api.py`, the
`save_settings` job, and a section in `docs/settings.md`.

## Calculation

A pure function next to `models/budget/bom.py` (working name
`activity_requirements()`), returning a data-only dataclass in the BoM style
with one row per (leaf component, entry, matching HitEfficiency).

The input is one component. The function evaluates only **leaf components**
(non-Assembly), so no multiplier is ever taken from an Assembly. A leaf
component yields itself. An Assembly yields every leaf in its subtree, found
by walking `Assembly.children`.

For each leaf and each entry:

1. Resolve the location from the component (`inherited_location`) plus the
   entry override.
2. Select HitEfficiencies by (source name, location, norm, material). Bulk
   and surface fall out of `multiplier`. No match gives an explicit "no hit
   efficiency" row.
3. `required = target_rate / (hit_roi * multiplier_value * copies)`.

`copies` is the sum, over every placement path from the `relativeto` root down
to the leaf that passes through the requested component, of the product of the
placement weights along the path. This mirrors how `find_sourceterms` scopes
terms (`assemblyRoot` plus `assemblyPath__component`), but it is computed by
walking `Assembly.children` placements directly, not via SourceTerms. With no
`relativeto`, the root is the requested component itself, so a leaf requested
on its own has copies 1. `relativeto` is otherwise handled as elsewhere
(`application/relativeto.py`, `budget_root`).

### Uncertainties (important)

`AsymmetricUncertainty` division is unreliable: it treats the inputs as
independent and logs a warning (`docs/uncertainties.md`). So **no AU is ever
divided**. Before the division, reduce every uncertain input to a plain
`float * unit`:

- `hit_roi` (an AU quantity from `hiteff.all_scalars`) and the multiplier
  value, if uncertain, are each reduced with one rule, following
  `hiteff.get_livetime` and `grouping.size`:
  - a limit (`isupperlimit()`) becomes `get_upper_limit(0.9)`,
  - a measurement becomes `nominal_value`.
  A limit must never fall through to its nominal value, because that is zero
  and would divide by zero.
- Report option `hit_basis`:
  - `nominal` (default): the rule above.
  - `upper90`: always `get_upper_limit(0.9)` of the hit efficiency. A larger
    hit efficiency lowers the required activity, so this is the conservative
    choice.
- The target rate is a plain pint quantity.

The output is plain pint quantities with no uncertainty. Each row carries an
`is_limit` flag (true when the hit efficiency was reduced from a limit), in
which case the value is a bound, not an estimate. Unit checks use pint
strictly, per `AGENTS.md`. Add a short note to `docs/uncertainties.md`.

## Report, API and UI

- The report is for **one component** (a leaf, or an Assembly covering all its
  leaf descendants). There is no multi-component selection and no bulk button
  on the components overview.
- API first (`AGENTS.md`): the report data comes from an object table
  `activityrequirements`, registered in `table_api.py` with
  `@object_table(..., ('component',))`, and typed cells in
  `application/tables.py`. The object is the component id in the URL. The
  query takes `relativeto`, `roi`, `rate` (with unit) and `hit_basis`. All
  inputs are small, so plain GET query parameters are enough.
- The web page calls that endpoint and holds no calculation logic. Page
  `view_activityrequirements.html` loads the table asynchronously (as
  `view_billofmaterials.html` does). It has the relativeto picker, with a new
  entry in `TARGETS` in `relativeto.py`, and a form for ROI (from
  `hiteffdbconfig.rois`), rate and unit.
- Entry point: a tab or button on the component view page (`viewbase.html`).
- Reading only, so no job is needed. Nothing is mutated.

## Later: subclasses

The shared part is location resolution, HE matching, copies and the plain-value
reduction. The final "required quantity" step is separate, so an exposure
variant (days of exposure instead of specific activity) can reuse everything
else. A function with a swappable final step is enough, not a class hierarchy.

## Testing

Follow the `tests/test_bom.py` fixtures. Cases:

- bulk and surface entries (location suffix) on one leaf component,
- a component with no assays at all,
- an Assembly requested: rows only for its leaf descendants, none for the
  Assembly or intermediate Assemblies,
- `relativeto` with a leaf placed several times (copies), including copies
  that only count paths through the requested component,
- no matching hit efficiency,
- a hit efficiency that is a limit (`is_limit`, no divide-by-zero),
- `hit_basis=upper90` vs `nominal`,
- a check that no AU division or correlation warning is logged,
- settings and API round trip,
- the table endpoint and the page.

## Open items for implementation

None known. If the leaf-only rule or the copies walk turns up a surprise
(e.g. a placement cycle or a very deep tree), stop and revisit this spec.
