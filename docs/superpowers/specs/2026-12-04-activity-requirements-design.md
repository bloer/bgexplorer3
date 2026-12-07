# Activity requirements report - design

## Goal

Given a target rate for an ROI, report the specific activity (mBq/kg, the
codebase's unit for mass-normalized rates) each leaf component would need, per
source, to produce exactly that rate on its own. This is the inverse of the bill
of materials. It must work for components that have no assay values.

## Decisions (agreed with the user)

- Nothing is configured. There is no `VersionSettings` change and no new
  `SourceCategory` (`target` already exists and means something else).
- The sources are **discovered**: one in-memory `EmissionSource` per unique
  `HitEfficiency.source` that has a rate-norm hit efficiency in the version.
  Existing assays and SourceTerms are ignored. Nothing is persisted and the
  terms cache is not used.
- The transient sources use the `per_piece` multiplier with a rate of 1 Bq, so
  one calculation yields the activity each piece needs. Specific activity is
  then that activity divided by the leaf's mass. Other outputs (activity per
  surface area, days of exposure) become further final steps on the same
  per-piece result.
- For now the only output is specific activity in mass units: one column per
  source.
- The target is **per-component**: each row answers "what activity would this
  component alone need to hit the target". No subtree sums, no budget shares.
- The target ROI and rate are entered **on the report page** (query
  parameters, so links are shareable). Nothing about the target is saved.
- Naming: report = "Activity requirements"; result = "required specific
  activity". Do not call the sources "targets".

## Calculation

A function next to `models/budget/bom.py`, `activity_requirements()`, returns a
data-only dataclass in the BoM style.

The input is one component. Only **leaf components** (non-Assembly) are
evaluated, so no multiplier is taken from an Assembly. A leaf component yields
itself. An Assembly yields every leaf in its subtree, found by walking
`Assembly.children`. The walk gives every placement path from the `relativeto`
root (default: the requested component) to a leaf that passes through the
requested component, with the product of the placement weights (the copies).

Per path the real, unsaved `SourceTerm` machinery is used (never `clean()` or
`save()`):

1. `SourceTerm(version_tag, assemblyRoot=root, assemblyPath=path, source=s,
   spec=None)` then `derive()` sets `location` (from `inherited_location`, since
   there is no spec entry), `weight` (the placement weights), `material` and
   `rate_multiplier` (1 for `per_piece`). None of these depends on the source,
   so one term per path is derived once and retargeted per source.
2. `HitEffIndex.load` and `.match` find the hit efficiencies by (source,
   location), material (none or the leaf's) and norm. The `per_piece`
   multiplier has the `rate` norm, and so do all other rate multipliers, so a
   hit efficiency matches exactly as it would for a real SourceTerm.
3. For each matching hit efficiency, `TermCalculator.scalars` gives the ROI
   per Bq in display units, with the path's weight included.

For a leaf and source the contributions of all paths and hit efficiencies are
summed (as plain numbers, below) into `H`, the ROI per Bq of activity in each
piece, summed over all copies. The required activity per piece is
`A = target / H` and the required specific activity `A / mass`.

Sources are evaluated in isolation. Chains such as U238 to Ra226 (`addsources`)
are not applied, so a source that only matters through its daughters is
reported as it is: with its own hit efficiencies.

Hit efficiencies for flux and absolute norms are not used.

### Uncertainties (important)

`AsymmetricUncertainty` division is unreliable: it treats the inputs as
independent and logs a warning (`docs/uncertainties.md`). So **no AU is ever
divided**. Each hit efficiency's ROI value from `TermCalculator` is reduced to a
plain float before summing:

- a limit (`isupperlimit()`) becomes `get_upper_limit(0.9)`,
- a measurement becomes `nominal_value`, or `get_upper_limit(0.9)` when
  `hit_basis=upper90`.

A limit must never fall through to its nominal value, because that is zero and
would divide by zero. The mass is reduced the same way (nominal). The target
rate is a plain pint quantity.

The output is plain pint quantities with no uncertainty. Each result carries an
`is_limit` flag, true when any contributing hit efficiency was a limit: the sum
`H` is then an upper bound, so `A` is a lower bound, and the page shows a `> `
prefix. A measurement combined with a limit is flagged too.

### Cases that give no value

Each cell has either a value or a short note, never an exception:

- no matching hit efficiency for the source at the leaf's location: "no hit
  efficiency",
- the matching hit efficiencies lack the ROI: "no `<roi>`",
- the leaf has no mass (the default `0 kg`): "no mass",
- the total is zero: "zero hit efficiency".

If only some of the copies have a matching hit efficiency (for example two
paths to the same leaf resolve to different locations), the value is computed
from the copies that do and carries the note "hit efficiency for N of M copies".
A leaf with no placement path through the requested component does not occur:
an empty Assembly has no rows.

## Report, API and UI

- The report is for **one component** (a leaf, or an Assembly covering all its
  leaf descendants). There is no multi-component selection and no bulk button.
- API first (`AGENTS.md`): the data comes from an object table
  `activityrequirements`, registered in `table_api.py` with
  `@object_table(..., ('component',))`, with typed cells built in
  `application/tables.py`. The query takes `roi`, `rate` (with unit),
  `hit_basis`, `relativeto` and optionally repeated `sources` to limit the
  columns. Bad input is HTTP 400.
- The table is a pivot: one row per leaf component, a copies column, and one
  column per source. Columns come from the response, so the page builds its
  header from them.
- The page `view_activityrequirements.html` has the form (ROI, rate, hit basis,
  sources, relativeto) and loads the table asynchronously, as
  `view_billofmaterials.html` does, with no calculation logic. DataTables
  `colvis` buttons let users hide source columns, plus copy and CSV export.
- `relativeto` is a select of the components that contain the requested one,
  instead of the existing picker page, which lists components by their
  SourceTerms (this report ignores SourceTerms).
- Entry point: a tab on the component view page (`viewbase.html`).
- Reading only, so no job is needed.

## Deferred

- Location override and surface requirements. The extension point is to derive
  the term with `location_auto=False` and set `location` on the unsaved term,
  with a surface `Multiplier` for the final step.
- Other outputs: the per-piece activity `A` is already computed per cell, so
  activity per surface or days of exposure are another final step.

## Testing

Follow the `tests/test_bom.py` fixtures. Cases:

- a single leaf and a component with no assays at all,
- an Assembly requested: rows only for leaf descendants,
- `relativeto` with a leaf placed several times (copies), including paths that
  avoid the requested component,
- several sources, as separate columns, and the `sources` filter (including an
  unknown name),
- no matching hit efficiency, the material mismatch, no mass, an empty
  Assembly,
- a hit efficiency that is a limit (`is_limit`, no divide-by-zero), a limit mixed
  with a measurement, partial coverage,
- `hit_basis=upper90` against `nominal`,
- no AU division or correlation warning logged,
- round trip: an unsaved mass-multiplier SourceTerm with the reported rate gives
  the target through the existing TermCalculator,
- the table endpoint (including every 400) and the page.

## Known limits

- The table is as wide as the number of rate-norm sources. The `sources` filter
  and `colvis` are the mitigation.
- Leaves times sources is unmeasured performance. Check it on a large assembly
  during implementation and report the figure.
