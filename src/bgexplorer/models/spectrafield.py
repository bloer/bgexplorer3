""" The `spectra` of a HitEfficiency: large, so usually left out of queries.

`SpectraField.__get__` returns a `Spectra`, which is the only way to reach
the spectra of a document. The names of the spectra are always answered, from
the stored `spectra_keys`. Their data is answered only if it was loaded; what
happens otherwise is set by the environment variable BGEXPLORER_SPECTRA_FETCH:
`strict` raises `SpectrumNotLoaded`, and `lazy` (the default) fetches just what
is asked for from the database and logs a warning, so the places that should
have loaded it can be found. Writes keep `spectra_keys` and `spectra_digest`
in step, and change only the spectra they name, so a document with spectra
left out can be edited and saved without touching the stored spectra.

`doc._data['spectra']` and `doc.to_mongo()` bypass this. For a document that
left the spectra out, `to_mongo()` shows them as empty, and only `save()`
(which saves just what changed) is safe.
"""
from mongoengine import MapField
import logging
import os
log = logging.getLogger(__name__)

__all__ = ['SpectrumNotLoaded', 'Spectra', 'SpectraField', 'fetch_mode']


class SpectrumNotLoaded(ValueError):
    """ A spectrum was asked for that exists but was not loaded """


def fetch_mode() -> str:
    """ 'strict' or 'lazy', from BGEXPLORER_SPECTRA_FETCH (default 'lazy') """
    mode = os.environ.get('BGEXPLORER_SPECTRA_FETCH', 'lazy')
    if mode not in ('strict', 'lazy'):
        raise ValueError("BGEXPLORER_SPECTRA_FETCH must be 'strict' or "
                         f"'lazy', not '{mode}'")
    return mode


def _projectable(name: str) -> bool:
    """ Whether `spectra.<name>` can be a database projection or update path
    that means only this spectrum
    """
    return bool(name) and '.' not in name and '__' not in name \
        and not name.startswith('$')


class Spectra:
    """ The spectra of one document. Free to ask: `names()`, `in`, `len`,
    iteration, `loaded()`, `is_complete()`. Needing the data: `[name]`, `get`,
    `items`, `values`. Writes: `set`, `remove`, `rename`, `replace`.
    """
    __slots__ = ('_doc', '_d')
    # mongoengine's _clear_changed_fields() walks getattr(doc, 'spectra')
    _reverse_db_field_map = {}

    def __init__(self, doc, d):
        self._doc = doc
        self._d = d

    def __repr__(self):
        return f'<Spectra of {self._doc.id}: {self._known_names()}>'

    # names

    def _known_names(self):
        """ The names without any fetching, or None if they are unknown """
        doc = self._doc
        if doc._created:
            return list(self._d)
        keys = doc._data.get('spectra_keys')
        return None if keys is None else list(keys)

    def names(self) -> list:
        """ The names of all the spectra, loaded or not. If the document
        doesn't know them (stored without `spectra_keys`, or loaded without
        it) that is an error in strict mode, and in lazy mode they are read
        from the database.
        """
        names = self._known_names()
        if names is None:
            if fetch_mode() == 'strict':
                raise SpectrumNotLoaded(
                    f"The names of the spectra of {self._doc.id} were not "
                    "loaded")
            self._fetch(None)
            names = list(self._d)
            # not marked as changed: the database is unchanged
            self._doc._data['spectra_keys'] = list(names)
        return names

    def __iter__(self):
        return iter(self.names())

    def __len__(self):
        return len(self.names())

    def __contains__(self, name):
        return name in self.names()

    def loaded(self) -> list:
        """ The names of the spectra that are in memory """
        return list(self._d)

    def loaded_items(self) -> list:
        """ `(name, spectrum)` of the spectra that are in memory """
        return list(self._d.items())

    def is_complete(self) -> bool:
        """ Whether every spectrum is in memory. False if the names are not
        known; never fetches or raises
        """
        names = self._known_names()
        return names is not None and all(name in self._d for name in names)

    def require_complete(self):
        """ Raise SpectrumNotLoaded unless every spectrum is in memory,
        whatever the fetch mode: for what must not copy part of the data
        """
        if not self.is_complete():
            raise SpectrumNotLoaded(
                f"Spectra of {self._doc.id} were not all loaded; load the "
                "document with all_fields()")

    # data

    def _fetch(self, names):
        """ Read spectra `names` (all if None) that are not in memory from the
        database, without marking anything changed
        """
        doc = self._doc
        if names is not None and all(_projectable(n) for n in names):
            proj = {f'spectra.{name}': 1 for name in names}
        else:
            proj = {'spectra': 1}
        log.warning("lazy-loading spectra %s of %s",
                    'all' if names is None else names, doc.id)
        row = type(doc)._get_collection().find_one({'_id': doc.id}, proj)
        field = type(doc)._fields['spectra'].field
        for name, value in ((row or {}).get('spectra') or {}).items():
            if name in self._d or (names is not None and name not in names):
                continue
            dict.__setitem__(self._d, name,
                             None if value is None else field.to_python(value))

    def _load(self, names):
        missing = [name for name in names if name not in self._d]
        if not missing:
            return
        if fetch_mode() == 'strict':
            raise SpectrumNotLoaded(
                f"Spectra {missing} of {self._doc.id} were not loaded")
        self._fetch(missing)

    def __getitem__(self, name):
        if name not in self.names():
            raise KeyError(name)
        self._load([name])
        return self._d[name]

    def get(self, name, default=None):
        if name not in self.names():
            return default
        return self[name]

    def items(self) -> list:
        names = self.names()
        self._load(names)
        return [(name, self._d[name]) for name in names]

    def values(self) -> list:
        return [value for _, value in self.items()]

    # writes

    def _track(self) -> bool:
        """ Whether `spectra_keys` and `spectra_digest` are to be kept in
        step by hand. A document that was not saved yet gets them in `clean`
        """
        if self._doc._created:
            return False
        self.names()
        return True

    @staticmethod
    def _unset(mapping, name):
        """ Remove `name` from a map field of the document, even if it was
        not loaded, marking only that key as changed
        """
        if name in mapping:
            del mapping[name]
        else:
            mapping._instance._mark_as_changed(f'{mapping._name}.{name}')

    def _digest(self, hist):
        return type(self._doc)._fields['spectra'].digest(hist)

    def _rewrite(self, name, hist, remove=False):
        """ Write a spectrum whose name can't be part of an update path (it
        has a '.') by rewriting the whole field: all of it has to be loaded
        """
        if not self.is_complete():
            if fetch_mode() == 'strict':
                raise SpectrumNotLoaded(
                    f"Spectrum '{name}' of {self._doc.id} can only be "
                    "written with all the spectra loaded")
            self._fetch(None)
        if remove:
            dict.__delitem__(self._d, name)
        else:
            dict.__setitem__(self._d, name, hist)
        self._doc._mark_as_changed('spectra')
        self._derive()

    def set(self, name: str, hist) -> None:
        """ Add or replace spectrum `name` """
        track = self._track()
        if track and not _projectable(name):
            return self._rewrite(name, hist)
        self._d[name] = hist
        if track:
            doc = self._doc
            if name not in doc.spectra_keys:
                doc.spectra_keys.append(name)
            doc.spectra_digest[name] = self._digest(hist)

    def remove(self, name: str) -> None:
        """ Remove spectrum `name`, which need not be loaded. KeyError if
        there isn't one
        """
        track = self._track()
        if name not in self.names():
            raise KeyError(name)
        if track and not _projectable(name):
            return self._rewrite(name, None, remove=True)
        self._unset(self._d, name)
        if track:
            doc = self._doc
            doc.spectra_keys.remove(name)
            self._unset(doc.spectra_digest, name)

    def rename(self, old: str, new: str) -> None:
        """ Rename spectrum `old` to `new`, which must not exist """
        if old not in self.names():
            raise KeyError(old)
        if new == old:
            return
        if new in self.names():
            raise KeyError(f"Spectrum '{new}' already exists")
        hist = self[old]
        self.remove(old)
        self.set(new, hist)

    def replace(self, mapping) -> None:
        """ Replace all the spectra, wherever they came from """
        setattr(self._doc, 'spectra', dict(mapping))

    def _derive(self):
        doc = self._doc
        d = self._d
        doc.spectra_keys = list(d)
        doc.spectra_digest = {name: self._digest(value)
                              for name, value in d.items()}

    def derive_for_save(self):
        """ For the document's `clean`: a new document has its names and
        digests made from its spectra. Any other has kept them in step
        """
        if self._doc._created:
            self._derive()


class SpectraField(MapField):
    """ A map of spectra by name, read through `Spectra`. `digest` makes the
    string to store in `spectra_digest` for a spectrum
    """
    def __init__(self, field=None, digest=None, **kwargs):
        super().__init__(field, **kwargs)
        self.digest = digest

    def __get__(self, instance, owner=None):
        if instance is None:
            return self
        d = super().__get__(instance, owner)
        # BaseDocument.__init__ gets every unset field to apply its default
        return None if d is None else Spectra(instance, d)

    def __set__(self, instance, value):
        if isinstance(value, Spectra):
            # mongoengine's reload(), copying what another document loaded,
            # with its names. They are left to the document
            super().__set__(instance, dict(value._d))
            return
        super().__set__(instance, value)
        if instance._initialised:
            spectra = self.__get__(instance, type(instance))
            if spectra is not None:
                spectra._derive()
