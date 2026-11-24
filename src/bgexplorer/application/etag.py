""" Validators for conditional requests on documents.

The ETag of a document is a weak validator over its storage id and revision:
`revision` is increased by every change to the stored content of one copy of
a document, and the storage id is replaced whenever a version gets another
copy (copy-on-write, merge, import). The hash keeps the storage id out of the
API. `modified` is not used because it only has millisecond resolution and the
loops of bulk updates share one value.

`If-Match` is compared weakly, although RFC 9110 asks for strong comparison,
because the tag we send is weak and clients send it back as they got it.
"""
import datetime
import hashlib
from werkzeug.http import http_date
from .api import APIError


def _digest(doc) -> str:
    return hashlib.sha1(f'{doc.id}:{doc.revision}'.encode()).hexdigest()[:16]


def document_etag(doc) -> str:
    """ The ETag header value of the saved document `doc`. It changes with
    every change to the document, and is the same whenever it is read again
    """
    return f'W/"{_digest(doc)}"'


def validator_headers(doc) -> dict:
    """ The headers that tell a client what version of `doc` it was given.
    `modified` is stored as local time without a zone """
    modified = doc.modified.astimezone(datetime.timezone.utc)
    return {'ETag': document_etag(doc),
            'Last-Modified': http_date(modified),
            'Cache-Control': 'private, no-cache'}


def add_validators(response, doc):
    """ Put the validators of `doc` on `response`, and return it """
    response.headers.update(validator_headers(doc))
    return response


class NotModified(APIError):
    """ The client already has the current `doc`: answered with 304 and no
    body """
    def __init__(self, doc):
        super().__init__("Not modified", 304, headers=validator_headers(doc))


def check_preconditions(doc, request) -> None:
    """ Apply the `If-Match` and `If-None-Match` headers of `request` to the
    saved document `doc`. Raises APIError(412) if the client's copy is not the
    current one, so that a change would overwrite another's, and NotModified
    if a GET or HEAD is for a document that the client already has
    """
    tag = _digest(doc)
    if request.if_match and not request.if_match.contains_weak(tag):
        raise APIError("The document has changed since you read it; "
                       "get it again and repeat your change", 412,
                       headers=validator_headers(doc))
    if request.if_none_match and request.if_none_match.contains_weak(tag):
        if request.method in ('GET', 'HEAD'):
            raise NotModified(doc)
        raise APIError("The document already exists in this state", 412,
                       headers=validator_headers(doc))
