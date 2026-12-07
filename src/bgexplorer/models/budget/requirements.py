""" Activity requirements: the inverse of the bill of materials. Given a
target rate for an ROI, the specific activity each leaf component would need,
for each source, to give exactly that rate on its own.

The sources are one in-memory EmissionSource per source name of the version's
rate-normalized hit efficiencies, each a rate of 1 Bq per piece. They are
placed in unsaved SourceTerms that go through the usual hit efficiency matching
and rate calculation, ignoring every assay and saved SourceTerm. The activity of
each piece is the target over the ROI per Bq, summed over all copies.

No AsymmetricUncertainty is divided (see docs/uncertainties.md): the ROI of
each hit efficiency is first reduced to a plain number, so the results are
plain Quantities.
"""
import math
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple
from pint.errors import PintError
from ..asymmetric import AsymmetricUncertainty
from ..common import Quantity, units as unitreg
from ..fields import QuantityField
from ..component import Assembly, Component
from ..emissionspec import EmissionSource, Multiplier
from ..hiteff import HitEfficiency, NormMultiplier
from ..settings import get_settings
from ..sourceterm import HitEffIndex, SourceTerm
from ..termcalc import TermCalculator
from .bom import Link

HIT_BASES = ('nominal', 'upper90')


@dataclass(frozen=True)
class Requirement:
    """ The specific activity one source needs in one component. `required`
    is None when it can't be calculated, and `note` says why. If `is_limit`,
    a hit efficiency was an upper limit, so `required` is a lower bound
    """
    required: Optional[Quantity] = None
    is_limit: bool = False
    note: str = ''


@dataclass(frozen=True)
class RequirementRow:
    """ A leaf component, its copies, and a Requirement per source name """
    component: Link
    copies: float
    cells: Dict[str, Requirement]


@dataclass(frozen=True)
class Requirements:
    roi: str
    target: Quantity
    hit_basis: str
    relativeto: Optional[Link]
    sources: Tuple[str, ...]
    rows: Tuple[RequirementRow, ...]


class _Hits:
    """ What the hit efficiencies of one source add up to in one leaf: the
    ROI per Bq of activity in each piece, over all its copies, in display
    units
    """
    def __init__(self):
        self.total = 0.0
        self.covered = 0.0
        self.lacking = False
        self.limit = False


_RATE = re.compile(r'([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*'
                   r'([A-Za-z_µ%][\w/*^. ()-]{0,39})')


def parse_rate(text: str) -> Quantity:
    """ A rate such as '5 mdru': a number and a unit, not an expression, since
    the text comes from a request. Raises ValueError if it can't be read
    """
    if not text.strip():
        raise ValueError("Enter a target rate with its unit")
    try:
        rate = QuantityField()._fromstr(text)
    except Exception as e:
        raise ValueError(f"Can't read the unit of the rate {text!r}: {e}"
                         ) from e
    if isinstance(rate.m, AsymmetricUncertainty):
        if rate.m.sigma > 0 or rate.m.sigmaup > 0:
            raise ValueError("fThe rate must be a float, not limit or uncertain")
        rate = unitreg.Quantity(rate.m.mode, rate.u)
    return rate

def rate_sources(version: str) -> List[str]:
    """ The names of the sources with a hit efficiency normalized to a rate """
    return sorted(HitEfficiency.select_version(version)(
        norm=NormMultiplier.rate).distinct('source'))


def requirement_rois(version: str) -> List[Tuple[str, str]]:
    """ (key, display unit) of the scalars and ROIs a target can be set for """
    config = get_settings(version, create=False).hiteffdbconfig
    keys = dict.fromkeys([roi.key for roi in config.rois]
                         + list(config.display_scalars))
    return [(key, f'{config.scalar_unit(key):~P}') for key in keys
            if config.scalar_unit(key) is not None]


def containing_components(component: Component) -> List[Component]:
    """ The assemblies that contain `component` at any depth, by name """
    found = {}
    todo = [component]
    while todo:
        for parent in todo.pop().find_parents():
            if parent.original_id not in found:
                found[parent.original_id] = parent
                todo.append(parent)
    return sorted(found.values(), key=lambda c: c.name)


def _plain(value, upper: bool = False):
    """ `value` as a plain number or float * unit, and whether it was an
    upper limit. A limit, or any value if `upper`, becomes its 90 % upper
    limit and otherwise the nominal value, so a limit never becomes zero
    """
    unit = value.u if isinstance(value, Quantity) else None
    magnitude = value.m if unit is not None else value
    limit = False
    if isinstance(magnitude, AsymmetricUncertainty):
        limit = bool(magnitude.isupperlimit())
        magnitude = float(magnitude.get_upper_limit(0.9)
                          if limit or upper else magnitude.nominal_value)
    else:
        magnitude = float(magnitude)
    return (magnitude if unit is None
            else unitreg.Quantity(magnitude, unit)), limit


def _magnitude(value) -> float:
    return float(getattr(value, 'm', value))


def _leaf_paths(root: Component, requested: Component) -> list:
    """ (placement path, leaf) for every path from `root` to a leaf that goes
    through `requested` (or is it)
    """
    wanted = requested.original_id
    found = False
    result = []

    def walk(node, path, through, stack):
        nonlocal found
        through = through or node.original_id == wanted
        found = found or through
        if not isinstance(node, Assembly):
            if through:
                result.append((path, node))
            return
        if node.original_id in stack:
            raise ValueError(f"{node.name} contains itself")
        for placement in node.children:
            walk(placement.component, path + (placement,), through,
                 stack | {node.original_id})

    walk(root, (), False, frozenset())
    if not found:
        raise ValueError(f"{requested.name} is not inside {root.name}")
    return result


def _link(component: Component, relativeto: Optional[Component]) -> Link:
    return Link(component.name, 'component', str(component.original_id),
                relativeto=(None if relativeto is None
                            else str(relativeto.original_id)))


def _unit_source(name: str) -> EmissionSource:
    """ A source of 1 Bq in each piece, which matches the hit efficiencies of
    any rate multiplier
    """
    return EmissionSource(name=name, multiplier=Multiplier.per_piece,
                          rate=unitreg.Quantity(1, 'Bq'))


def _source_names(version: str, sources: Optional[Sequence[str]]
                  ) -> List[str]:
    available = rate_sources(version)
    if not sources:
        return available
    wanted = sorted(set(sources))
    unknown = [name for name in wanted if name not in available]
    if unknown:
        raise ValueError("No hit efficiencies normalized to a rate for "
                         + ', '.join(unknown))
    return wanted


def _add_hits(hits: _Hits, matches, term, calc, roi: str, upper: bool):
    """ Add the ROI of each of `matches` for the unsaved `term` to `hits` """
    counted = False
    for hiteff in matches:
        term.hiteffs = [hiteff]
        value = calc.scalars(term).get(roi)
        if value is None:
            hits.lacking = True
            continue
        hit, limit = _plain(value, upper)
        hits.total += hit
        hits.limit = hits.limit or limit
        counted = True
    if counted:
        hits.covered += term.weight


def _specific_activity(leaf: Component, activity: Quantity):
    """ `activity`, of each piece of `leaf`, per mass, or None and why not.
    The final step: other outputs replace it
    """
    mass = Multiplier.mass.getvalue(leaf)
    if mass is not None:
        mass = _plain(mass)[0]
    if mass is None or _magnitude(mass) <= 0:
        return None, 'no mass'
    try:
        return (activity / mass).to(Multiplier.mass.valid_units), ''
    except PintError as e:
        raise ValueError(f"The mass of {leaf.name}, {mass}, doesn't have "
                         f"units of mass: {e}") from e


def _requirement(leaf: Component, hits: _Hits, copies: float, roi: str,
                 target: float) -> Requirement:
    if hits.covered == 0:
        return Requirement(note=(f'no {roi}' if hits.lacking
                                 else 'no hit efficiency'))
    if hits.total <= 0:
        return Requirement(note='hit efficiency is not positive')
    activity = unitreg.Quantity(target / hits.total, 'Bq')
    required, note = _specific_activity(leaf, activity)
    if required is None:
        return Requirement(note=note)
    notes = []
    if hits.limit:
        notes.append('upper limit of the hit efficiency')
    if copies - hits.covered > 1e-9 * copies:
        notes.append(f'hit efficiency for {hits.covered:g} of {copies:g} '
                     'copies')
    return Requirement(required, hits.limit, '; '.join(notes))


def activity_requirements(component: Component, roi: str, rate: Quantity,
                          relativeto: Optional[Component] = None,
                          hit_basis: str = 'nominal',
                          sources: Optional[Sequence[str]] = None,
                          version: Optional[str] = None) -> Requirements:
    """ The specific activity that each leaf of `component` (itself, if it is
    not an assembly) needs, for each source, to give `rate` in the scalar or
    ROI `roi` by itself. The sources are those with rate-normalized hit
    efficiencies, or only the names in `sources`. Placements are counted from
    `relativeto` (default `component`) down, through `component`. `hit_basis`
    is 'nominal', or 'upper90' to use the 90 % upper limit of every hit
    efficiency. Raises ValueError for anything the caller must fix.
    """
    if hit_basis not in HIT_BASES:
        raise ValueError(f"hit_basis must be one of {', '.join(HIT_BASES)}, "
                         f"not {hit_basis!r}")
    version = version or component.active_version
    config = get_settings(version, create=False).hiteffdbconfig
    display = config.scalar_unit(roi)
    if display is None:
        raise ValueError(f"{roi!r} is not a scalar or ROI with a display "
                         "unit in the settings")
    try:
        target = rate.to(display)
    except PintError as e:
        raise ValueError(f"The units of the rate, {rate.u}, don't match "
                         f"{roi} ({display})") from e
    if not (math.isfinite(target.m) and target.m > 0):
        raise ValueError("The target rate must be a positive, finite number")
    names = _source_names(version, sources)
    unit_sources = {name: _unit_source(name) for name in names}

    root = relativeto or component
    terms = []
    for path, leaf in _leaf_paths(root, component):
        term = SourceTerm(version_tag=version, assemblyRoot=root,
                          assemblyPath=list(path),
                          source=_unit_source('requirement'), spec=None)
        term.derive()
        terms.append((leaf, term))
    index = HitEffIndex(version)
    index.load({(name, term.location) for _, term in terms for name in names})
    calc = TermCalculator(config)
    upper = hit_basis == 'upper90'

    leaves = {}
    for leaf, term in terms:
        entry = leaves.setdefault(
            leaf.original_id, [leaf, 0.0, {name: _Hits() for name in names}])
        entry[1] += term.weight
        for name in names:
            term.source = unit_sources[name]
            _add_hits(entry[2][name], index.match(term), term, calc, roi,
                      upper)
    rows = tuple(
        RequirementRow(_link(leaf, relativeto), copies,
                       {name: _requirement(leaf, hits[name], copies, roi,
                                           _magnitude(target))
                        for name in names})
        for leaf, copies, hits in sorted(leaves.values(),
                                         key=lambda e: e[0].name))
    return Requirements(
        roi, unitreg.Quantity(_magnitude(target), display), hit_basis,
        None if relativeto is None else _link(relativeto, None),
        tuple(names), rows)
