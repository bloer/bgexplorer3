---
title: Activity requirements
nav_order: 5.5
---

# Activity requirements
{: .no_toc }

1. TOC
{:toc}

The **Activity Requirements** tab of a component answers the inverse of the
bill of materials: given a target rate in a region of interest (ROI), how
active would each part have to be, by itself, to give that rate? It is meant
for setting radiopurity requirements for parts that have not been assayed.

It needs no configuration. The report ignores the assays and source terms
that exist, and uses only the component tree (masses, placements and
locations) and the hit efficiencies of the version.

## Asking

Choose the ROI, type the target rate with its units (e.g. `5 mdru`; it must
have the units of the ROI) and press Calculate. The optional fields are:

- **Hit efficiency**: use the nominal value of each hit efficiency (the
  default), or its 90% upper limit, which gives smaller requirements.
- **Relative to (copies and locations)**: a component that contains the
  requested one, see [Copies](#copies).
- **Sources**: the sources to report. With none selected, all are reported.

## What is calculated

The sources are the ones that have a hit efficiency normalized to a rate (per
Bq, or per Bq/kg, and so on), found automatically from the version's hit
efficiencies. Hit efficiencies normalized to a flux or an absolute rate are
skipped, and decay chains (e.g. U238 to Ra226) are not applied: each source
is evaluated on its own hit efficiencies only.

For each part that has no children (a **leaf**) of the requested component,
and for each source, the report places 1 Bq of the source in every copy of
the part, finds the hit efficiencies that match the locations and materials
the usual way, and adds up the ROI they give. Then

```
required activity per piece = target / (ROI per Bq, summed over all copies)
specific activity           = required activity per piece / mass of the piece
```

and the table shows the specific activity in mBq/kg, one column per source.
Assemblies are not rows: only their leaves are, and the requirement of each is
independent of the others, i.e. it is the activity that this part alone would
need.

### Copies

A part can be placed many times. The **copies** column counts the placements
of the part inside the requested component (a part placed twice in an
assembly that is placed three times in the requested one has six). If you
choose a larger component in **Relative to**, the copies are multiplied by
the number of times the requested component is placed in it, so you can ask
what each part needs for the target rate of the whole larger component. Only
placements that go through the requested component are counted. The target is
for all copies together, so the more copies, the lower the requirement for each.

The chosen component also sets the locations. A part that has no location of
its own is placed at the location of the placement that holds it, but only
placements below the component you are relative to count. A generic part
placed at a location in a larger assembly can therefore show *no hit
efficiency* when the requested component is on its own, and values once you
choose the assembly that places it.

## Reading the table

- A value with a `> ` prefix is a bound: the requirement was calculated from a
  hit efficiency that is only an upper limit, so the part may be allowed
  to be hotter than shown, but not the other way round.
- An empty cell has the reason in it: *no hit efficiency* (nothing matches
  the part's location and material), *no mass* (the part has no mass, so
  there is no specific activity), or *no \<roi\>* (the hit efficiency does not
  have the chosen ROI).
- A note on a value, shown on hover, says if only some of the copies have a
  hit efficiency (e.g. *hit efficiency for 1 of 2 copies*), in which case the
  requirement is calculated from those alone, or that it uses the upper limit
  of the hit efficiency.
- The **Columns** button hides and restores columns (e.g. sources you do not
  care about), and the Copy and CSV buttons export what is shown.

## From the API

The table is available as `GET
/api/v1/versions/<v>/component/<id>/tabledata/activityrequirements`, with the
query `roi` and `rate` (both required, e.g. `rate=5 mdru`) and optional
`relativeto` (the id of a containing component), `hit_basis` (`nominal` or
`upper90`) and `sources` (repeat it for several). See the
[API reference](api.md#table-data). A bad request is a `400` with a message.

## Not available yet

- Overriding the location of a part, to ask what a part would need *if it were
  somewhere else*.
- Requirements for other outputs, such as surface activity or radon
  exposure; only specific activity (mBq/kg) is reported.
- Source chains, and sources that only have a flux or absolute hit efficiency.
