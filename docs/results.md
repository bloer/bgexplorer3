---
title: Results
nav_order: 5
---

# Results
{: .no_toc }

1. TOC
{:toc}

Every component and assembly has a **Results** tab. It shows the background
from everything in it: a table of contributions, interactive budget plots, and
spectra. All three follow the same filters.

The values shown are the hit efficiency scalars, regions of interest and
spectra chosen for display in the version [settings](settings.html#hit-efficiency-display),
in their display units.

## Background contributions

![The background contributions table](assets/images/contributions.png)

The table has a row for each component in the tree, at every level, indented
by depth, and a column for each displayed scalar. Each value is the sum of
everything below it, with its uncertainty. The first two levels below the top
are shown; the levels below them start collapsed. A row with components inside
has an arrow in front of its name, to show or hide them, and **Expand all** and
**Collapse all** open or close every row. Rows without a value, e.g. for
components the filters leave out, are dimmed. Symmetric uncertainties are written in the
last digits, e.g. `1.1948(27)` is 1.1948 ± 0.0027; asymmetric ones as a
superscript and subscript; and limits as `< 1.1×10⁻⁵`. When the budget plots are filtered, the table only
includes the SourceTerms that pass, and says how many of them that is.

**Export CSV** and **Export JSON** download the table as `contributions.csv`
or `contributions.json`, with the same filters, and every level, also the
collapsed ones. A row has its `outline`, numbered as on the bill of materials
(`1`, `1.1`, `1.2`, `2`, ..., empty for the top row), its `depth` (0 for the
top) and its `path`, the dotted ids of the placements from the top. A
spreadsheet may read an outline like `1.10` as the number 1.1; format the
column as text before you open the file. The values are plain numbers in the display units of the
headings, not the formatted text. After the values come two columns for each of
them, `<name> lower uncertainty [unit]` and `<name> upper uncertainty [unit]`
(the value's name and unit, the unit last): the 1σ uncertainties below and
above the value, positive, in the same units (0 for a number without
uncertainty). An upper limit is exported as its 90% upper limit
in the value column, looks like any other number there, and has empty
uncertainty columns. The CSV
starts with a byte order mark so that Excel reads the units correctly, and a
name that starts with `=`, `+`, `-` or `@` gets a leading `'` so that a
spreadsheet does not run it as a formula; the JSON keeps the names as they
are. The JSON is an object with `rows`, the rows above, and `_export`, where
the table comes from: the version tag, when that version last changed, the
bgexplorer release, and the component's id and name.

## Budget plots

![The budget plots](assets/images/budget.png)

The budget plots break down one result, chosen with **Result**, four ways:

- by **component**, with the first two levels below the top shown and the
  levels below them collapsed. A row with components inside, below the first
  level, has a blue **+** or a red **−** before its name: click it to show or
  hide the rows inside;
- by **material** (components without a material are listed by name);
- by **isotope**, i.e. source name;
- by **source category**, e.g. assay, radon, activation.

Values are drawn as circles with 1σ error bars, and upper limits as triangles
on lines ending at their 90% upper limit. A row that is a sum of measurements
and limits is a measurement; it is only a limit if everything in it is.

The colour of a marker is the row's mean [confidence rating](model.md) of its
components, rounded to the nearest of the five classes 1 to 5 (halves round
up), with a key above the plots. Dark gray means unrated. The mean is weighted
by each source term's size, i.e. its value (or its 90% upper limit, for
limits), over the source terms that pass the filters, so a component that
contributes little hardly moves it:

    mean = Σ(size × rating) / Σ(size), over the rated source terms

Unrated source terms are left out of the mean, so a row is dark gray only if
none of it is rated. Hovering shows the exact mean and the fraction of the
row's size that is unrated, which the colour alone hides. Assemblies average
over all the components beneath them. Components saved before the rating
existed count as unrated until they are saved again.

{: .note }
Error bars and limits use different confidence levels, so a value that
includes a large limit can have an error bar reaching less far than the limit
alone would.

**Hide below** hides rows smaller than a percentage of the total. All panels
share one horizontal axis: drag across a chart to zoom, double-click to zoom
out.

### Filtering

The plots filter each other, crossfilter style:

- **Click** a label to keep only its contributions; click again to undo.
- **Ctrl-click** (Cmd-click on a Mac) a label to remove its contributions.
- **Hold Shift** to pick several labels; they are applied when you release
  Shift.
- Each chart is filtered by the others; its own selection is shaded.
- Rows ending in ← are inside the row above, with one ← for each level.

The info box shows how many SourceTerms pass all filters, the filtered and
unfiltered totals, and the active filters, each with ✕ to remove it, and
**reset all**.

The filters are kept in the page's URL, so a filtered view can be bookmarked
or shared.

All sums are done on the server, so the filtered totals keep the
[correlations](uncertainties.html) between their parts: e.g. two components
using the same assay add their uncertainties linearly.

## Spectra

![The spectrum plot](assets/images/spectra.png)

The spectrum plot shows one **Spectrum** at a time. **Show** chooses the total
only, or a breakdown by component, isotope, material or source category; the
largest four groups are drawn, and the rest summed as "other". **log x** and
**log y** switch the axes.

The shaded bands are 1σ errors. Bins that are upper limits are shaded, more
lightly, up to their one-sided 1σ (84.13%) upper limit.

## Results relative to an assembly

A component can be placed in several assemblies. Its Results tab normally
shows the component on its own. Add `?relativeto=<assembly id>` to the URL of
its Results tab to show only its contribution as placed in that assembly,
including the placement weights; the page then says "as placed in" the
assembly. The setting is kept when you switch tabs.
