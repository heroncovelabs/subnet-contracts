"""Deterministic producer/consumer compatibility matrices and Markdown grids.

``build_compatibility_matrix`` accepts either the canonical mapping form::

    {
        "alpha": {
            "producer": {...producer manifest...},
            "consumer": {...consumer requirements...},
        },
        ...
    }

or a list/tuple of entry mappings::

    [
        {"name": "alpha", "producer": {...}, "consumer": {...}},
        ...
    ]

``producer_manifest`` and ``consumer_requirements`` are accepted as aliases for
``producer`` and ``consumer``. Supplying both spellings for the same role is
ambiguous and raises ValueError. Entry mappings may carry unrelated metadata,
which is ignored; the nested documents are passed unchanged to
:func:`subnet_contracts.compat.check_manifest_compatibility`, so its validation
and ValueError messages propagate.

Names must be non-empty, non-whitespace strings and are preserved exactly.
Names in list/tuple form must be unique. Names are ordered with plain
``sorted()``. The result is a fresh JSON-compatible mapping exactly shaped as::

    {
        "producers": [names...],
        "consumers": [names...],
        "matrix": {producer_name: {consumer_name: compat_result}},
    }

``producers`` and ``consumers`` are independent lists with identical sorted
contents. Every self-pair and every directed cross-pair is present; rows are
producers and columns are consumers. Each cell is the unmodified result of
``check_manifest_compatibility``: a ``compatible`` bool plus sorted
``breaking_changes`` and ``warnings`` lists. Empty input yields empty axes and
an empty matrix.

``render_matrix_markdown`` renders that shape as a deterministic GitHub-style
table. The container, axes, name uniqueness, required rows/columns/cells, and
the ``compatible`` bool are validated. Axes are copied before sorting, so
manually shuffled axes render identically. Output has the form::

    | Producer \\ Consumer | alpha | beta |
    | --- | --- | --- |
    | alpha | compatible | incompatible |
    | beta | incompatible | compatible |

There is no trailing newline. Cell text is exactly ``compatible`` or
``incompatible``. Backslashes and pipes in names are escaped, and CR/LF are
replaced with spaces so names cannot break the table. An empty matrix renders
exactly ``| Producer \\ Consumer |`` followed by ``| --- |``. Malformed matrices
raise ValueError or TypeError with useful field paths. Neither function mutates
its input.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .compat import check_manifest_compatibility

__all__ = ["build_compatibility_matrix", "render_matrix_markdown"]

_PRODUCER_KEYS = ("producer", "producer_manifest")
_CONSUMER_KEYS = ("consumer", "consumer_requirements")
_HEADER_LABEL = "Producer \\ Consumer"


def _require_mapping(value: Any, where: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{where}: must be a mapping")
    return value


def _validate_name(name: Any, where: str) -> str:
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"{where}: must be a non-empty/non-whitespace string")
    return name


def _role_document(
    entry: Mapping[str, Any],
    primary: str,
    alias: str,
    role: str,
    where: str,
) -> Any:
    has_primary = primary in entry
    has_alias = alias in entry
    if has_primary and has_alias:
        raise ValueError(
            f"{where}: supplying both {primary!r} and {alias!r} for {role} is ambiguous"
        )
    if has_primary:
        return entry[primary]
    if has_alias:
        return entry[alias]
    raise ValueError(f"{where}.{role}: missing required {role} document")


def _entry_documents(entry: Mapping[str, Any], where: str) -> tuple[Any, Any]:
    return (
        _role_document(entry, _PRODUCER_KEYS[0], _PRODUCER_KEYS[1], "producer", where),
        _role_document(entry, _CONSUMER_KEYS[0], _CONSUMER_KEYS[1], "consumer", where),
    )


def build_compatibility_matrix(manifests: Any) -> dict[str, Any]:
    """Build a complete compatibility matrix from producer/consumer documents.

    ``manifests`` is either the canonical mapping ``{name: entry}`` or a
    list/tuple of ``{"name": name, ...}`` entry mappings. Entries use
    ``producer``/``consumer`` keys, with ``producer_manifest`` and
    ``consumer_requirements`` accepted as aliases; supplying both spellings
    for one role raises ValueError. Entry containers must be mappings and both
    documents are required. Unrelated entry metadata is ignored.

    Returns ``{"producers": [...], "consumers": [...], "matrix": {...}}`` with
    names ordered by plain ``sorted()``, independent producer/consumer lists,
    and every directed pair present. Each cell is the unmodified result of
    :func:`check_manifest_compatibility`; malformed documents therefore raise
    that function's ValueError. Other malformed input raises ValueError or
    TypeError with a field path. The input is never mutated.
    """
    if isinstance(manifests, Mapping):
        entries: list[tuple[str, Mapping[str, Any], str]] = []
        for name, entry in manifests.items():
            where = f"manifests[{name!r}]"
            entries.append(
                (_validate_name(name, where), _require_mapping(entry, where), where)
            )
    elif isinstance(manifests, (list, tuple)):
        entries = []
        for index, entry in enumerate(manifests):
            where = f"manifests[{index}]"
            entry = _require_mapping(entry, where)
            if "name" not in entry:
                raise ValueError(f"{where}.name: is required")
            name = _validate_name(entry["name"], f"{where}.name")
            entries.append((name, entry, where))
    else:
        raise TypeError(
            "manifests: must be a mapping of names to entry mappings or a "
            "list/tuple of entry mappings"
        )

    documents: dict[str, tuple[Any, Any]] = {}
    for name, entry, where in entries:
        if name in documents:
            raise ValueError(f"{where}: duplicate name {name!r}")
        documents[name] = _entry_documents(entry, where)

    producers = sorted(documents)
    consumers = sorted(documents)
    matrix = {
        producer: {
            consumer: check_manifest_compatibility(
                documents[producer][0], documents[consumer][1]
            )
            for consumer in consumers
        }
        for producer in producers
    }
    return {"producers": producers, "consumers": consumers, "matrix": matrix}


def _validate_axis(axis: Any, where: str) -> list[str]:
    if not isinstance(axis, (list, tuple)):
        raise TypeError(f"{where}: must be a list or tuple of names")
    names: list[str] = []
    seen: set[str] = set()
    for index, name in enumerate(axis):
        name_where = f"{where}[{index}]"
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"{name_where}: must be a non-empty/non-whitespace string")
        if name in seen:
            raise ValueError(f"{name_where}: duplicate name {name!r}")
        seen.add(name)
        names.append(name)
    return names


def _escape_name(name: str) -> str:
    return (
        name.replace("\\", "\\\\")
        .replace("|", "\\|")
        .replace("\r", " ")
        .replace("\n", " ")
    )


def _format_row(cells: list[str]) -> str:
    return "| " + " | ".join(cells) + " |"


def render_matrix_markdown(matrix: Any) -> str:
    """Render a compatibility matrix as a deterministic GitHub-style table.

    ``matrix`` must be a mapping with ``producers``, ``consumers``, and
    ``matrix`` keys. Axes must be lists/tuples of unique, non-empty,
    non-whitespace strings. Every producer needs a row mapping and every
    producer/consumer intersection needs a cell mapping whose ``compatible``
    value is an actual bool; violations raise ValueError or TypeError with a
    field path. Extra container keys, rows, cells, and cell fields are ignored.

    Names are copied and ordered with plain ``sorted()`` before rendering, so
    shuffled axes still produce identical output. The header is
    ``| Producer \\ Consumer |`` followed by consumer columns, a ``| --- |``
    separator row, and one row per producer. Cells are exactly ``compatible``
    or ``incompatible``; the result has no trailing newline. Backslashes and
    pipes in names are escaped and CR/LF become spaces. The input is never
    mutated.
    """
    if not isinstance(matrix, Mapping):
        raise TypeError("matrix: must be a mapping")
    for key in ("producers", "consumers", "matrix"):
        if key not in matrix:
            raise ValueError(f"matrix.{key}: is required")

    producers = _validate_axis(matrix["producers"], "matrix.producers")
    consumers = _validate_axis(matrix["consumers"], "matrix.consumers")
    cells = matrix["matrix"]
    if not isinstance(cells, Mapping):
        raise TypeError("matrix.matrix: must be a mapping")

    for producer in producers:
        row_where = f"matrix.matrix[{producer!r}]"
        if producer not in cells:
            raise ValueError(f"{row_where}: missing row for producer")
        row = cells[producer]
        if not isinstance(row, Mapping):
            raise TypeError(f"{row_where}: must be a mapping")
        for consumer in consumers:
            cell_where = f"{row_where}[{consumer!r}]"
            if consumer not in row:
                raise ValueError(f"{cell_where}: missing compatibility cell")
            cell = row[consumer]
            if not isinstance(cell, Mapping):
                raise TypeError(f"{cell_where}: must be a mapping")
            if "compatible" not in cell:
                raise ValueError(f"{cell_where}.compatible: is required")
            if not isinstance(cell["compatible"], bool):
                raise ValueError(f"{cell_where}.compatible: must be a bool")

    producer_names = sorted(producers)
    consumer_names = sorted(consumers)
    lines = [
        _format_row([_HEADER_LABEL] + [_escape_name(name) for name in consumer_names]),
        _format_row(["---"] * (len(consumer_names) + 1)),
    ]
    for producer in producer_names:
        row = cells[producer]
        statuses = [
            "compatible" if row[consumer]["compatible"] else "incompatible"
            for consumer in consumer_names
        ]
        lines.append(_format_row([_escape_name(producer)] + statuses))
    return "\n".join(lines)