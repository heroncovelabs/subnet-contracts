"""Deterministic tests for the sunlight source document vault."""

import hashlib
import json
from dataclasses import FrozenInstanceError

import pytest

from subnet_contracts.sunlight.source_document_vault import (
    SourceDocumentVault,
    derive_citation_id,
)

PDF = b"%PDF-1.7\nsynthetic agenda\n%%EOF\n"
HTML = b"<!DOCTYPE html><html><body>Synthetic minutes</body></html>"
URL = "https://records.example.gov/meetings/agenda.pdf"
T0 = "2026-01-01T00:00:00Z"
T1 = "2026-01-02T00:00:00Z"


def _add(vault, content=PDF, **overrides):
    kwargs = {
        "jurisdiction_id": "town-a",
        "document_type": "agenda",
        "official_url": URL,
        "retrieved_at": T0,
    }
    kwargs.update(overrides)
    return vault.add(content, **kwargs)


def test_add_records_provenance_and_original_bytes():
    vault = SourceDocumentVault()
    doc = _add(vault, bytearray(PDF), title=" Agenda ", meeting_date="2026-01-05")

    assert doc.sha256 == hashlib.sha256(PDF).hexdigest()
    assert doc.size_bytes == len(PDF)
    assert doc.media_type == "application/pdf"
    assert doc.title == "Agenda"
    assert doc.first_retrieved_at == "2026-01-01T00:00:00.000000Z"
    assert doc.citation_id == derive_citation_id("town-a", "agenda", URL, doc.sha256)
    assert vault.get_bytes(doc.citation_id) == PDF
    assert vault.verify(doc.citation_id, PDF)
    assert not vault.verify(doc.citation_id, PDF + b" ")
    with pytest.raises(FrozenInstanceError):
        doc.sha256 = "0" * 64


@pytest.mark.parametrize(
    "content",
    [
        HTML,
        b"\xef\xbb\xbf\n<!-- portal -->\n<html lang='en'></html>",
        "<html></html>".encode("utf-16"),
    ],
)
def test_html_is_recognised(content):
    assert _add(SourceDocumentVault(), content).media_type == "text/html"


def test_refetch_keeps_citation_id_and_collects_retrievals():
    vault = SourceDocumentVault()
    first = _add(vault, retrieved_at=T1)
    again = _add(vault, retrieved_at="2025-12-31T19:00:00-05:00", title="Agenda")
    repeat = _add(vault, retrieved_at=T0)

    assert first.citation_id == again.citation_id == repeat.citation_id
    assert len(vault) == 1
    assert repeat.retrievals == (
        "2026-01-01T00:00:00.000000Z",
        "2026-01-02T00:00:00.000000Z",
    )
    assert repeat.title == "Agenda"


def test_changed_content_is_a_new_document_and_old_one_survives():
    vault = SourceDocumentVault()
    old = _add(vault)
    new = _add(vault, PDF + b"amended", retrieved_at=T1)

    assert old.citation_id != new.citation_id
    assert vault.find(official_url=URL) == (old, new)
    assert vault.get_bytes(old.citation_id) == PDF


def test_find_filters_exactly():
    vault = SourceDocumentVault()
    agenda = _add(vault)
    minutes = _add(vault, HTML, document_type="minutes", retrieved_at=T1)
    docket = _add(vault, jurisdiction_id="town-b", document_type="docket")

    assert vault.find(document_type="minutes") == (minutes,)
    assert vault.find(jurisdiction_id="town-b") == (docket,)
    assert set(vault.find(sha256=agenda.sha256)) == {agenda, docket}
    assert list(vault)[-1] == minutes


def test_index_json_is_independent_of_insertion_order():
    left, right = SourceDocumentVault(), SourceDocumentVault()
    _add(left)
    _add(left, HTML, document_type="minutes")
    _add(right, HTML, document_type="minutes")
    _add(right)

    assert left.to_index_json() == right.to_index_json()
    documents = json.loads(left.to_index_json())["documents"]
    assert [d["citation_id"] for d in documents] == sorted(
        d.citation_id for d in left
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"content": b""},
        {"content": b"plain text"},
        {"document_type": "memo"},
        {"jurisdiction_id": "  "},
        {"official_url": "ftp://records.example.gov/a"},
        {"official_url": "https://user:pw@records.example.gov/a"},
        {"official_url": "https://records.example.gov:99999/a"},
        {"retrieved_at": "2026-01-01T00:00:00"},
        {"retrieved_at": "yesterday"},
        {"meeting_date": "2026-02-30"},
        {"title": ""},
    ],
)
def test_invalid_input_is_rejected_without_indexing(overrides):
    vault = SourceDocumentVault()
    with pytest.raises(ValueError):
        _add(vault, **overrides)
    assert len(vault) == 0


def test_conflicting_metadata_leaves_record_unchanged():
    vault = SourceDocumentVault()
    doc = _add(vault, title="Agenda")

    with pytest.raises(ValueError, match="title"):
        _add(vault, title="Other", retrieved_at=T1)
    assert vault.get(doc.citation_id) == doc


def test_wrong_types_and_unknown_ids():
    vault = SourceDocumentVault()
    with pytest.raises(TypeError):
        _add(vault, "not bytes")
    with pytest.raises(KeyError):
        vault.get("sdv1:missing")
