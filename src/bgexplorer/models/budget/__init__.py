""" Break down a component's background budget by child component, isotope,
material or source category, like the summary plots in e.g. the nEXO
sensitivity papers. The breakdowns can be filtered to drill down into the
model, crossfilter style.

Every SourceTerm's results are in the version's display units (see
`termcalc`), so the breakdowns are sums over a `TermTable`.
"""
from .filters import GROUPBY, BudgetFilter
from .terms import available_scalars, term_table
from .termtable import TermTable
from .grouping import COMPONENT_DEPTH, cached_filtered, filtered_cached
from .dashboard import dashboard
from .table import table, table_columns, table_headings
from .bom import bom, bom_columns
from .spectra import spectrum_breakdown, spectrum_names
from .requirements import (activity_requirements, containing_components,
                           rate_sources, requirement_rois)

__all__ = ['activity_requirements', 'containing_components', 'rate_sources',
           'requirement_rois','GROUPBY', 'BudgetFilter', 'TermTable', 'available_scalars',
           'term_table', 'COMPONENT_DEPTH', 'cached_filtered',
           'filtered_cached', 'dashboard', 'table', 'table_columns', 'bom',
           'bom_columns', 'table_headings',
           'spectrum_breakdown', 'spectrum_names']
