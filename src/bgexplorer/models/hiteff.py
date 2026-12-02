from mongoengine.fields import (StringField, MapField, UUIDField, ListField,
                                SortedListField, IntField, DynamicField,
                                EnumField, FloatField, DictField)
from mongoengine.errors import ValidationError
from mongoengine import queryset_manager, signals
from pymongo import UpdateOne
from .. import jobs
from ..versioning.verdoc import DynamicVersionedDocument, check_writable
from .fields import (QuantityField, UncertainQuantityField, HistogramField,
                     utostr)
from .common import units as unitreg
from .histogram import (Histogram, check_bin_edges, bins_match,
                        describe_bins)
from . import settings
from enum import Enum
import hashlib
import datetime
import logging
import numpy as np
log = logging.getLogger(__name__)


dbalias = "hiteffdb"


def spectrum_digest(hist) -> str:
    """ `"<units> <binsunit> <sha1>"` of a spectrum, or 'none'. The hash
    covers the values, uncertainties and bin edges (not the random
    variable ids)
    """
    if hist is None:
        return 'none'
    sha = hashlib.sha1()
    for array in (hist.hist.m.mode, hist.hist.m.s0, hist.hist.m.s1,
                  hist.bin_edges.m):
        sha.update(np.ascontiguousarray(array, dtype='<f8').tobytes())
    return (f'{utostr(hist.hist.u)} {utostr(hist.bin_edges.u)} '
            f'{sha.hexdigest()}')


class NormMultiplier(Enum):
    """ What a HitEfficiency is multiplied by: a source's rate times its
    multiplier, see `emissionspec.Multiplier.norm`. An `absolute` one is
    already a rate in the detector, and is only scaled
    """
    rate = 'rate'
    flux = 'flux'
    flux_per_sr = 'flux_per_sr'
    absolute = 'absolute'

    @property
    def units(self):
        return _NORM_UNITS[self]


_NORM_UNITS = {NormMultiplier.rate: unitreg.Unit('1/s'),
               NormMultiplier.flux: unitreg.Unit('1/s/cm**2'),
               NormMultiplier.flux_per_sr: unitreg.Unit('1/s/cm**2/sr'),
               NormMultiplier.absolute: unitreg.Unit('')}


class HitEfficiency(DynamicVersionedDocument):
    """ Document describing how efficiently radiation from a given source at
    a given location is converted to hits in the sensitive detector. Usually
    these are produced by Monte Carlo simulations. This is a DynamicDocument
    so any metadata is permitted

    Required attributes:
       source (str): What is the radiation source? Match name from assay, etc.
       location (str): Where the source is located relative to the detector
                       usually the name of a MC volume
       norm (NormMultiplier): To convert HitEfficiency to rates in detector,
                              multiply by emission rate in some units,
                              usually 'rate' (decays/s), but can be
                              'flux' (primaries/s/cm**2),
                              'flux_per_sr' (primaries/s/cm**2/sr) or
                              'absolute' (already a rate, e.g. cosmics, only
                              scaled by the source's dimensionless rate).
                              Only matches sources whose multiplier has
                              this norm
       scalars (dict): Single-value hit efficiencies (as asym. uncertainties
                      with units), such as integral counts over some ROI
       spectra (dict): histograms of hit efficiencies

    Suggested metadata:
       nprimaries: number of primary particles simulated
       primary_spectrum: filename or representation of the spectrum of
                         particles thrown e.g. simulating (alpha,n) neutrons
       primary_particle: name of primary particle
       primary_yield: when simulating e.g. neutrons or equilibrium gammas, the
              average neutrons or gammas emitted per parent isotope decay
       material: only match components made of this material, e.g. for
                 (alpha,n) neutron yields
       biasweight: any biasing applied to the simulation
       livetime: In rare cases the simulation or spectrum is absolutely
                 normalized, e.g. coherent neutrino backgrounds or dark current
                 In this case livetime can be recorded rather than calculated
       version: software version information
       files: filenames used for calculation
       uuids: UUIDs of files used
       date: date entry was created

    If nprimaries is provided, the simulation livetime will be displayed where
    appropriate as (nprimaries*biasweight / (emissionrate*yield))

    Queries against the database are made against (source, location,
    material). A HitEfficiency with no material matches any material.
    Multiple responses are grouped by (primary_particle, primary_spectrum).
    """
    VERSION_LABEL_FIELDS = ('source', 'location')

    @queryset_manager
    def objects(cls, qs):
        """ The spectra are large: load them with `.all_fields()` """
        return qs.exclude('spectra')

    # required metadata and results
    source = StringField(required=True)
    location = StringField(required=True)
    norm = EnumField(NormMultiplier, required=True,
                     default=NormMultiplier.rate)
    scalars = MapField(UncertainQuantityField(allownone=True),
                      required=False, default=dict)
    spectra = MapField(HistogramField(allownone=True),
                       required=False, default=dict)
    rois = MapField(UncertainQuantityField(allownone=True),
                    required=False, default=dict, derived=True)

    # optional but suggested metadata
    nprimaries = IntField(required=False)
    primary_particle = StringField(required=False)
    primary_spectrum = DynamicField(required=False)
    primary_yield = FloatField(required=False, default=1)
    primary_area = QuantityField(required=False, units='cm**2')
    primary_volume = QuantityField(required=False, units='cm**3')
    material = StringField(default=None)
    biasweight = FloatField(required=False, default=1)
    livetime = QuantityField(units='s', required=False)
    version = DynamicField(required=False)
    files = SortedListField(StringField(), required=False)
    uuids = SortedListField(UUIDField(), required=False)
    date = DynamicField(required=False)
    extra_metadata = DictField()

    # for internal use
    scalars_keys = ListField(StringField(), derived=True)
    spectra_keys = ListField(StringField(), derived=True)
    # `spectrum_digest` of each spectrum, so versions can be compared
    # without loading the spectra
    spectra_digest = MapField(StringField(), derived=True)

    meta = {
        'indexes': ['location', 'source', 'version', 'date',
                    'scalars_keys', 'spectra_keys']
    }

    @property
    def all_scalars(self) -> dict:
        """ Our scalars and ROIs by key. A scalar overrides an ROI with the
        same key
        """
        return self.rois | self.scalars

    def check_dbconfig(self, dbconfig):
        """ Make sure we are compatible with the HitEffDBconfig
        Raise ValidationError if not. Scalars or spectra that weren't loaded
        from the database are left alone.
        """
        # make sure units match the desired output, and bins the other
        # spectra of the same name
        binning = []
        for type_ in ('scalars', 'spectra'):
            if not self.is_loaded(type_):
                continue
            register = getattr(self, type_)
            for key, val in register.items():
                display_register = getattr(dbconfig, f'display_{type_}')
                if val is None or key not in display_register:
                    continue
                cfg = display_register[key]
                if (cfg.display_unit is not None
                        and not self.check_result_unit(val, cfg.display_unit)):
                    msg = f"{type_} {key} {val} has incorrect units"
                    raise ValidationError(msg)
                if type_ == 'spectra' and cfg.bin_edges is not None:
                    if problem := _binning_problem(key, val.bin_edges,
                                                   cfg.bin_edges):
                        binning.append(problem)
        if binning:
            raise ValidationError(
                "Spectra must have the same bins as the other spectra with "
                "their name:\n" + "\n".join(binning) + "\nTo replace them all, "
                "delete the spectra and ask an administrator to reset the "
                "binning in the settings")

        # evaluate all ROIs
        if not self.is_loaded('spectra'):
            return
        self.rois = dict()
        for roi in dbconfig.rois:
            roi.evaluate(self, store=True)

    def clean(self):
        super().clean()
        dbconfig = settings.get_settings(self.active_version).hiteffdbconfig
        self.check_dbconfig(dbconfig)
        if self.is_loaded('scalars'):
            self.scalars_keys = list(self.scalars)
        if self.is_loaded('spectra'):
            self.spectra_keys = list(self.spectra)
            self.spectra_digest = {key: spectrum_digest(value)
                                   for key, value in self.spectra.items()}

    @classmethod
    def digests_from_son(cls, spectra_son: dict) -> dict:
        """ `spectra_digest` of the stored (raw) `spectra` of a document """
        field = cls._fields['spectra'].field
        return {name: spectrum_digest(None if value is None
                                      else field.to_python(value))
                for name, value in spectra_son.items()}

    def __str__(self):
        return f"{self.source} - {self.location}"

    def _check_spectra_loaded(self):
        if not self.is_loaded('spectra'):
            raise ValueError("Spectra were not loaded for this document")

    def _check_spectrum_loaded(self, name):
        """ Raise ValueError if spectrum `name` exists but is not in this
        partly loaded document. A spectrum that does not exist is fine.
        """
        if (name in self.spectra or self.is_loaded('spectra')
                or name not in (self.spectra_keys or ())):
            return
        raise ValueError(f"Spectrum '{name}' was not loaded for this document")

    def add_spectrum(self, name: str, hist: Histogram,
                     overwrite: bool = False) -> None:
        """ Add spectrum `name` and save. Raises KeyError if it exists and
        not `overwrite`, ValidationError if units don't match the settings
        """
        self._check_spectra_loaded()
        name = name.strip()
        if not name:
            raise ValueError("A spectrum name is required")
        if name in self.spectra and not overwrite:
            raise KeyError(f"Spectrum '{name}' already exists")
        spectra = dict(self.spectra)
        spectra[name] = hist
        self.spectra = spectra
        self.save()

    def rename_spectrum(self, old: str, new: str) -> None:
        """ Rename spectrum `old` to `new` and save """
        self._check_spectra_loaded()
        new = new.strip()
        if old not in self.spectra:
            raise KeyError(f"No spectrum '{old}'")
        if not new:
            raise ValueError("A spectrum name is required")
        if new == old:
            return
        if new in self.spectra:
            raise KeyError(f"Spectrum '{new}' already exists")
        self.spectra = {new if k == old else k: v
                        for k, v in self.spectra.items()}
        self.save()

    def remove_spectrum(self, name: str) -> None:
        """ Delete spectrum `name` and save """
        self._check_spectra_loaded()
        if name not in self.spectra:
            raise KeyError(f"No spectrum '{name}'")
        self.spectra = {k: v for k, v in self.spectra.items() if k != name}
        self.save()

    @property
    def key(self):
        return self.id or (self.source, self.location)

    def get_result_unit(self, val):
        """ Determine the output unit for a value from scalars or spectra
        based on our norm value
        """
        if isinstance(val, Histogram):
            val = val.hist
        try:
            return (1 * val.u * self.norm.units).to_reduced_units().u
        except AttributeError:
            return None

    def check_result_unit(self, val, unit):
        """ Test whether the units we expect for output are compatible with
        `unit`, e.g. a user-selected display unit
        """
        if unit is None:
            return True
        if isinstance(unit, str):
            unit = unitreg(unit).u
        if result_unit := self.get_result_unit(val):
            return result_unit.is_compatible_with(unit)
        return True

    def get_livetime(self, emissionrate=None):
        if self.livetime is not None:
            return self.livetime
        if self.norm is NormMultiplier.absolute:
            # primaries can't be converted to a time without a rate
            return None
        # discard uncertainties
        try:
            if emissionrate.isupperlimit():
                emissionrate = emissionrate.get_upper_limit() * emissionrate.u
            else:
                emissionrate = emissionrate.nominal_value * emissionrate.u
        except AttributeError:
            # emissionrate is None
            pass

        try:
            return (self.nprimaries * self.biasweight /
                    (emissionrate * self.primary_yield)).to('second')
        except (AttributeError, TypeError):
            # nprimaries not provided
            pass
        except Exception:
            log.error("Error calculating livetime for HitEfficiency %s "
                      "(%s, %s)", self.key, self.source, self.location)
        return None


def _binning_problem(key: str, found, configured):
    """ A line saying what is wrong with the `found` bin edges of spectrum
    `key` given the `configured` ones, or None if they're acceptable
    """
    try:
        check_bin_edges(found)
    except ValueError as e:
        return f"spectrum {key}: {e}"
    if bins_match(found, configured):
        return None
    return (f"spectrum {key} has {describe_bins(found)} but the others have "
            f"{describe_bins(configured)}")


def require_no_spectra(version_settings, key: str) -> None:
    """ Raise ValidationError if any HitEfficiency in a version that uses
    `version_settings` has a spectrum named `key`
    """
    counts = {}
    for tag in version_settings.version_tags:
        n = HitEfficiency.select_version(tag)(spectra_keys=key).count()
        if n:
            counts[tag] = n
    if counts:
        found = ', '.join(f"{n} in {tag}" for tag, n in counts.items())
        raise ValidationError(
            f"Can't change the binning of spectrum {key} while hit "
            f"efficiencies have it ({found}). Delete those spectra first")


def reset_binning(version_settings, key: str) -> None:
    """ Forget the bins that spectrum `key` must have, so the next spectrum of
    that name defines them. Raises ValidationError if spectra of that name
    exist. Nothing else in the settings changes
    """
    check_writable(version_settings.active_version)
    require_no_spectra(version_settings, key)
    config = version_settings.hiteffdbconfig
    cfg = config.display_spectra.get(key)
    if cfg is None or cfg.bin_edges is None:
        return
    cfg.bin_edges = None
    # update rather than save, which would check the hit efficiencies and ROIs
    version_settings.update(set__hiteffdbconfig=config)
    settings.touch(version_settings.active_version)


def with_spectra(queryset, names=None):
    """ `queryset` of HitEfficiencies loading every field and only the
    spectra called `names` (all of them if None, none if empty). Undeclared
    (dynamic) attributes are not loaded unless `names` is None. A name that
    cannot be written as a projection path (`.`, `__`, a leading `$`, or
    empty) makes it load every spectrum, because a projection on it would
    silently load nothing.
    """
    if names is None:
        return queryset.all_fields()
    names = sorted(names)
    if any(not name or '.' in name or '__' in name or name.startswith('$')
           for name in names):
        return queryset.all_fields()
    others = [name for name in HitEfficiency._fields if name != 'spectra']
    return queryset.all_fields().only(
        *others, *(f'spectra.{name}' for name in names))


def _stored_units(version_tag: str, type_: str, key: str):
    """ (unit string, a value with that unit, norm) for each unique
    combination of unit and norm type of `key` in the version's
    HitEfficiencies, found in the database without loading them
    """
    # values are stored as the string a user typed, either
    # plain or as a dict with 'str' and 'id', or as a dict with 'units'
    value = f'${type_}.{key}'
    isstr = {'$eq': [{'$type': value}, 'string']}
    unitlist = HitEfficiency.select_version(version_tag).aggregate([
        {'$project': {'norm': 1,
                      'str': {'$cond': [isstr, value, f'{value}.str']},
                      'units': f'{value}.units'}},
        {'$group': {'_id': ['$units', '$norm', '$str']}}])
    for entry in unitlist:
        ustr, normstr, typed = entry['_id']
        if typed is not None:
            val = HitEfficiency.scalars.field.to_python(typed)
            ustr = str(val.u)
        elif ustr is None:
            # this hiteff doesn't have this key
            continue
        else:
            val = 1 * unitreg(ustr)
        yield ustr, val, normstr or 'rate'


def _check_display_unit(version_tag: str, type_: str, key: str, cfg) -> None:
    """ Raise ValidationError if the display unit of `cfg` conflicts with a
    HitEfficiency. If it has none, it is set from the HitEfficiencies
    """
    for ustr, val, normstr in _stored_units(version_tag, type_, key):
        testhe = HitEfficiency(norm=normstr)
        if cfg.display_unit is None:
            cfg.display_unit = testhe.get_result_unit(val)
        elif not testhe.check_result_unit(val, cfg.display_unit):
            raise ValidationError(
                f"display_{type_}: {key} the unit {cfg.display_unit} "
                f"conflicts with at least one HitEfficiency document, "
                f"which has units of {ustr}",
                field_name=f"hiteffdbconfig.display_{type_}")


def _check_rois(version_tag: str, rois) -> dict:
    """ Raise ValidationError if an ROI of `rois` can't be evaluated for, or
    has a display unit that conflicts with, a HitEfficiency. If it has no
    display unit, it is set from the HitEfficiencies. Each HitEfficiency is
    loaded once, for all of the ROIs. Returns the results for `store_rois`, as
    `(revision, {roi key: result})` by the original_id of each HitEfficiency
    that has a spectrum an ROI uses.
    """
    results = {}
    if not rois:
        return results
    spectra = {roi.link_spectrum for roi in rois if roi.link_spectrum}
    query = HitEfficiency.select_version(version_tag)(
        spectra_keys__in=list(spectra))
    for he in with_spectra(query, spectra).no_cache():
        values = {}
        for roi in rois:
            try:
                result = roi.evaluate(he, store=False)
            except ValidationError as e:
                raise ValidationError(
                    str(e), field_name="hiteffdbconfig.rois") from e
            if result is not None and roi.display_unit is None:
                roi.display_unit = he.get_result_unit(result)
            values[roi.key] = result
        results[he.original_id] = (he.revision, values)
    return results


def _roi_fingerprint(rois) -> list:
    """ What the results of the ROIs depend on """
    return [(roi.key, roi.link_spectrum, roi._definition()) for roi in rois]


def check_settings(version_settings) -> None:
    """ Every scalar, spectrum and ROI needs a display unit that agrees with
    all of the HitEfficiencies in the version. The ROIs are evaluated for all
    of the HitEfficiencies, and the results are kept on `version_settings` for
    when it is saved, so that they are only evaluated once.
    """
    config = version_settings.hiteffdbconfig
    for roi in config.rois:
        try:
            roi.clean()
        except ValidationError:
            # can't be evaluated. Validating the field that is wrong comes
            # next, and reports it with the key of the field
            return
    results = {}
    for tag in version_settings.version_tags:
        for type_ in ('scalars', 'spectra'):
            for key, cfg in getattr(config, f'display_{type_}').items():
                _check_display_unit(tag, type_, key, cfg)
        results[tag] = _check_rois(tag, config.rois)
    version_settings._roi_results = (_roi_fingerprint(config.rois), results)


def _without_ids(rois: dict) -> dict:
    """ The stored ROI results without the ids that every evaluation makes """
    return {key: ({k: v for k, v in value.items() if k != 'id'}
                  if isinstance(value, dict) else value)
            for key, value in rois.items()}


def store_rois(version_tag: str, rois, results: dict = None) -> int:
    """ Store the results of all of `rois` for the HitEfficiencies of
    `version_tag` that changed, returning how many that was. Every ROI is
    evaluated, whatever its key, so one that was redefined without being
    renamed is updated too. The results are written in a single bulk
    operation, after the HitEfficiencies shared with other versions were
    split off.

    `results` is what `_check_rois` returned for `version_tag`. Without it,
    each HitEfficiency is loaded and evaluated. With it, they are loaded
    without their spectra, and are only evaluated again if they changed since
    or have spectra that the ROIs use but weren't evaluated.
    """
    check_writable(version_tag)
    field = HitEfficiency._fields['rois']
    spectra = {roi.link_spectrum for roi in rois}
    changes = []
    shared = []
    queryset = with_spectra(
        HitEfficiency.select_version(version_tag),
        {roi.link_spectrum for roi in rois if roi.link_spectrum})
    total = queryset.count()
    for done, he in enumerate(queryset.no_cache(), 1):
        jobs.progress(done, total, stage='hit efficiencies')
        known = None if results is None else results.get(he.original_id)
        if known is not None and known[0] == he.revision:
            evaluated = known[1]
        elif (results is not None and known is None
                and spectra.isdisjoint(he.spectra_keys or ())):
            evaluated = {roi.key: None for roi in rois}
        else:
            full = he if results is None else HitEfficiency.select_version(
                version_tag).get(id=he.id)
            evaluated = {roi.key: roi.evaluate(full, store=False)
                         for roi in rois}
        stored = field.to_mongo(he.rois)
        values = field.to_mongo(evaluated)
        if _without_ids(values) == _without_ids(stored):
            continue
        changes.append((he.original_id, values))
        if len(he.version_tags) > 1:
            shared.append(he.id)
    if shared:
        HitEfficiency.select_version(version_tag)(id__in=shared).prepare_edit()
    now = datetime.datetime.now()
    if changes:
        # not save, or we'd get stuck in a loop
        HitEfficiency._get_collection().bulk_write([
            UpdateOne({'original_id': original_id,
                       'version_tags': version_tag},
                      {'$set': {'rois': values, 'modified': now},
                       '$inc': {'revision': 1}})
            for original_id, values in changes], ordered=False)
    return len(changes)


def update_rois(sender, document, **kwargs) -> None:
    """ Update the ROIs of all HitEfficiencies when the settings are saved,
    using the results of `check_settings` if they are still valid
    """
    rois = document.hiteffdbconfig.rois
    fingerprint, results = document.__dict__.pop('_roi_results', (None, {}))
    if fingerprint != _roi_fingerprint(rois):
        results = {}
    for tag in document.version_tags:
        store_rois(tag, rois, results.get(tag))


settings.VersionSettings.clean_hooks.append(check_settings)
signals.post_save.connect(update_rois, sender=settings.VersionSettings)
