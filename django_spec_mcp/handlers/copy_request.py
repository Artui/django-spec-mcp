from __future__ import annotations

from typing import Any

# What a handed request's body and parse state are stored under, which a copy
# reads and writes on the handed request rather than holding its own: the
# names ``HttpRequest`` reads and writes on ``self`` from Django 4.2 to 6.1, in
# ``body``, ``read``, ``_load_post_and_files`` and the ``encoding``,
# ``upload_handlers`` and ``multipart_parser_class`` setters, which a method
# override on the copy could not reach. The configuration names go with the
# parse they configure: the ``encoding`` setter discards the parsed ``POST``
# and the decoded ``GET``, so ``GET`` is shared with it, and the other two
# refuse once ``FILES`` is parsed, so a copy configuring itself alone would
# discard or refuse on the caller's parse. ``ASGIRequest``'s
# ``_post_parse_error`` is set in ``__init__`` and read by nothing, so it is
# not here. The test holding each name is on ``copy_request``.
_REQUEST_SHARES: frozenset[str] = frozenset(
    {
        "_body",
        "_stream",
        "_read_started",
        "_post",
        "_files",
        "_encoding",
        "GET",
        "_upload_handlers",
        "_multipart_parser_class",
    }
)


# DRF's ``Request`` parse cache, the same way: what ``data``, ``POST``,
# ``FILES`` and ``stream`` cache under these names, so a spec parsing through a
# copy leaves the parse on the caller's wrapper rather than a consumed stream
# for it to parse again. ``_content_type`` is never written by a parse: only
# ``__init__`` writes it, and DRF's ``clone_request`` on the new request it
# builds, so a copy never holds a value of its own for it, and it is not here.
_WRAPPER_SHARES: frozenset[str] = frozenset({"_data", "_files", "_full_data", "_stream"})


class _SharesBodyState:
    """The base of a copy ``copy_request`` makes, sharing names with the handed request."""

    _shared_names: frozenset[str]

    def __getattribute__(self, name: str) -> Any:
        return _holder(self, name).__getattribute__(name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name in type(self)._shared_names and isinstance(value, _SharesBodyState):
            value = object.__getattribute__(value, "_shares_with")
        _holder(self, name).__setattr__(name, value)

    def __delattr__(self, name: str) -> None:
        _holder(self, name).__delattr__(name)

    def _initialize_handlers(self) -> None:
        """Initialise the handed request's upload handlers, bound to it rather than to the copy."""
        object.__getattribute__(self, "_shares_with")._initialize_handlers()


def _holder(clone: _SharesBodyState, name: str) -> Any:
    """What ``name`` is read on for ``clone``: the handed request, or the copy itself."""
    if name in type(clone)._shared_names:
        return object.__getattribute__(clone, "_shares_with")
    return super(_SharesBodyState, clone)


def _sharing_class(
    cls: type, shared: frozenset[str], classes: dict[tuple[type, frozenset[str]], type]
) -> type:
    """A subclass of ``cls`` whose instances share ``shared`` with the request they copy."""
    made = classes.get((cls, shared))
    if made is None:
        namespace = {
            "__module__": cls.__module__,
            "__qualname__": cls.__qualname__,
            "_shared_names": shared,
        }
        made = classes.setdefault(
            (cls, shared), type(cls.__name__, (_SharesBodyState, cls), namespace)
        )
    return made


def copy_request(request: Any, classes: dict[tuple[type, frozenset[str]], type]) -> Any:
    """A copy of ``request`` for one in-process call to write its user to."""
    if isinstance(request, _SharesBodyState):
        cls: type = type(request)
        shared = type(request)._shared_names
        source = object.__getattribute__(request, "_shares_with")
    else:
        shared = _WRAPPER_SHARES if "_request" in request.__dict__ else _REQUEST_SHARES
        cls = _sharing_class(type(request), shared, classes)
        source = request
    clone: Any = object.__new__(cls)
    own = request.__dict__.copy()
    vars(clone).update((name, value) for name, value in own.items() if name not in shared)
    object.__setattr__(clone, "_shares_with", source)
    if "_request" in own:
        clone._request = copy_request(clone._request, classes)
    return clone


__all__ = ["copy_request"]
