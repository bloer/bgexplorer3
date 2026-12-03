""" Reading the spectrum files that are imported into hit efficiencies """
import json
from ..models.histogram import Histogram


def parse_spectrum(data: bytes, filename: str = '', units=None,
                   binsunit=None) -> Histogram:
    """ Read a Histogram from histogram JSON or CSV/TXT columns. `units` and
    `binsunit` are defaults for JSON and required units for columns
    """
    text = data.decode('utf-8-sig')
    if filename.lower().endswith('.json') or text.lstrip().startswith('{'):
        try:
            d = json.loads(text)
        except json.JSONDecodeError as e:
            raise ValueError(f"Not valid JSON: {e}")
        return Histogram.from_dict(d, units, binsunit)
    return Histogram.from_columns(text, units, binsunit)
