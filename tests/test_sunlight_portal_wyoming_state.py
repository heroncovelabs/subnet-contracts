import copy
import xml.etree.ElementTree as ET

import pytest

from subnet_contracts.sunlight.portal_wyoming_state import (
    ATOM_FILE,
    ICS_FILE,
    INDEX_FILE,
    build_wyoming_state_portal,
)

ATOM = "{http://www.w3.org/2005/Atom}"

SNAPSHOT = {
    "generated_at": "2026-06-01T08:00:00-06:00",
    "site_url": "https://portal.example.org/wy",
    "meetings": [
        {
            "id": "jac-council-2026-06-15",
            "jurisdiction": "town_of_jackson",
            "body": "Town Council",
            "title": "Regular meeting",
            "start": "2026-06-15T18:00:00-06:00",
            "location": "Town Hall, 150 E Pearl Ave",
            "source_url": "https://www.jacksonwy.gov/AgendaCenter/ViewFile/Agenda/_06152026",
        },
        {
            "id": "wy-jcorp-2026-06-10",
            "jurisdiction": "wy_legislature",
            "kind": "interim_committee",
            "body": "Joint Corporations, Elections & Political Subdivisions Interim Committee",
            "title": "Interim meeting",
            "start": "2026-06-10T08:30:00-06:00",
            "end": "2026-06-10T17:00:00-06:00",
            "location": "Teton County Library, Jackson",
            "source_url": "https://wyoleg.gov/Committees/Interim/2026/09",
            "agenda": [
                {"title": "Property tax <relief> options", "bill": "HB0042"},
                {"title": "Special district elections", "bill": "SF0099"},
                {"title": "Public comment"},
            ],
            "party": "ignored",
        },
        {
            "id": "teton-bcc-2026-06-15",
            "jurisdiction": "teton_county",
            "body": "Board of County Commissioners",
            "title": "Voucher meeting",
            "start": "2026-06-15T09:00:00-06:00",
            "source_url": "https://www.tetoncountywy.gov/AgendaCenter/ViewFile/Agenda/_06152026-1",
            "agenda": [{"title": "Approve vouchers"}],
        },
    ],
    "bills": [
        {
            "number": "HB0042",
            "session": "2026",
            "title": "Property tax relief",
            "source_url": "https://wyoleg.gov/Legislation/2026/HB0042",
            "sponsor": "ignored sponsor",
            "actions": [
                {"date": "2026-02-20", "action": "Passed 3rd reading"},
                {"date": "2026-02-10", "action": "Introduced"},
            ],
        },
        {
            "number": "HB0007",
            "session": "2026",
            "title": "Water rights, adjudication",
            "source_url": "https://wyoleg.gov/Legislation/2026/HB0007",
        },
    ],
}


def build(**changes):
    snapshot = copy.deepcopy(SNAPSHOT)
    snapshot.update(changes)
    return build_wyoming_state_portal(snapshot)


def unfold(ics):
    return ics.replace("\r\n ", "").split("\r\n")


def test_returns_three_files_and_is_deterministic():
    files = build()
    assert sorted(files) == sorted([INDEX_FILE, ICS_FILE, ATOM_FILE])
    assert files == build()


def test_index_lists_calendar_chronologically_across_jurisdictions():
    page = build()[INDEX_FILE]
    assert page.startswith("<!DOCTYPE html>")
    assert "<script" not in page
    first = page.index('id="meeting-wy-jcorp-2026-06-10"')
    second = page.index('id="meeting-teton-bcc-2026-06-15"')
    third = page.index('id="meeting-jac-council-2026-06-15"')
    assert first < second < third
    assert "Wyoming State Legislature" in page
    assert "Teton County" in page
    assert "Town of Jackson" in page
    assert "2026-06-10 08:30-06:00" in page
    assert 'datetime="2026-06-10T14:30:00Z"' in page


def test_index_escapes_text_and_ignores_unknown_keys():
    page = build()[INDEX_FILE]
    assert "Property tax &lt;relief&gt; options" in page
    assert "<relief>" not in page
    assert "ignored" not in page


def test_interim_section_lists_only_interim_agendas_with_bill_links():
    page = build()[INDEX_FILE]
    interim = page[page.index('<section id="interim">'):page.index('<section id="bills">')]
    assert "Joint Corporations" in interim
    assert "Voucher meeting" not in interim
    assert '<a href="#bill-HB0042">HB0042</a>' in interim
    assert "(SF0099)" in interim
    assert "#bill-SF0099" not in interim


def test_bill_dossier_orders_actions_and_cross_references_agendas():
    page = build()[INDEX_FILE]
    bills = page[page.index('<section id="bills">'):]
    assert bills.index('id="bill-HB0007"') < bills.index('id="bill-HB0042"')
    dossier = bills[bills.index('id="bill-HB0042"'):]
    assert "Latest action: 2026-02-20: Passed 3rd reading" in dossier
    assert dossier.index("2026-02-10: Introduced") < dossier.index("<li>2026-02-20")
    assert '<a href="#meeting-wy-jcorp-2026-06-10">' in dossier
    assert 'href="https://wyoleg.gov/Legislation/2026/HB0042"' in dossier
    no_actions = bills[bills.index('id="bill-HB0007"'):bills.index('id="bill-HB0042"')]
    assert "Latest action: None" in no_actions


def test_ics_events_in_utc_with_crlf_and_folding():
    ics = build()[ICS_FILE]
    assert ics.startswith("BEGIN:VCALENDAR\r\n")
    assert ics.endswith("END:VCALENDAR\r\n")
    assert all(len(line.encode("utf-8")) <= 75 for line in ics.split("\r\n"))
    lines = unfold(ics)
    assert lines.count("BEGIN:VEVENT") == 3
    assert "UID:wy-jcorp-2026-06-10@portal.example.org" in lines
    assert "DTSTART:20260610T143000Z" in lines
    assert "DTEND:20260610T230000Z" in lines
    assert "DTSTAMP:20260601T140000Z" in lines
    assert "LOCATION:Town Hall\\, 150 E Pearl Ave" in lines
    assert "URL:https://wyoleg.gov/Committees/Interim/2026/09" in lines
    description = next(line for line in lines if line.startswith("DESCRIPTION:Wyoming State"))
    assert "\\n1. Property tax <relief> options\\n2. Special district elections" in description
    starts = [line for line in lines if line.startswith("DTSTART:")]
    assert starts == sorted(starts)


def test_atom_feed_is_valid_xml_newest_first():
    root = ET.fromstring(build()[ATOM_FILE])
    assert root.tag == f"{ATOM}feed"
    assert root.findtext(f"{ATOM}id") == "https://portal.example.org/wy/"
    assert root.findtext(f"{ATOM}updated") == "2026-06-01T14:00:00Z"
    entries = root.findall(f"{ATOM}entry")
    assert len(entries) == 5
    updated = [entry.findtext(f"{ATOM}updated") for entry in entries]
    assert updated == sorted(updated, reverse=True)
    titles = [entry.findtext(f"{ATOM}title") for entry in entries]
    assert titles[0] == "Town Council: Regular meeting"
    assert titles[-1] == "HB0042: Introduced"
    links = {entry.find(f"{ATOM}link").get("href") for entry in entries}
    assert "https://wyoleg.gov/Legislation/2026/HB0042" in links
    terms = {entry.find(f"{ATOM}category").get("term") for entry in entries}
    assert terms == {"wy_legislature", "teton_county", "town_of_jackson"}


def test_empty_snapshot_renders_placeholders():
    files = build_wyoming_state_portal({"generated_at": "2026-06-01T00:00:00Z"})
    page = files[INDEX_FILE]
    assert "No meetings on record." in page
    assert "No interim committee meetings on record." in page
    assert "No bills tracked." in page
    assert "BEGIN:VEVENT" not in files[ICS_FILE]
    assert ET.fromstring(files[ATOM_FILE]).findall(f"{ATOM}entry") == []


def test_interim_meeting_without_agenda_is_marked_unpublished():
    meetings = copy.deepcopy(SNAPSHOT["meetings"])
    del meetings[1]["agenda"]
    page = build(meetings=meetings)[INDEX_FILE]
    assert "Agenda not yet published." in page


def meeting_with(**changes):
    meetings = copy.deepcopy(SNAPSHOT["meetings"])
    meetings[0].update(changes)
    return meetings


def bill_with(**changes):
    bills = copy.deepcopy(SNAPSHOT["bills"])
    bills[0].update(changes)
    return bills


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"meetings": meeting_with(source_url="https://example.com/agenda")}, "jacksonwy.gov"),
        ({"meetings": meeting_with(source_url="http://www.jacksonwy.gov/a")}, "HTTPS"),
        ({"meetings": meeting_with(source_url="https://wyoleg.gov/a")}, "jacksonwy.gov"),
        ({"meetings": meeting_with(source_url="https://jacksonwy.gov.evil.example/a")}, "jacksonwy.gov"),
        ({"meetings": meeting_with(jurisdiction="park_county")}, "jurisdiction"),
        ({"meetings": meeting_with(kind="interim_committee")}, "interim committees"),
        ({"meetings": meeting_with(kind="workshop")}, "kind"),
        ({"meetings": meeting_with(id="Bad ID")}, "slug"),
        ({"meetings": meeting_with(start="2026-06-15T18:00:00")}, "UTC offset"),
        ({"meetings": meeting_with(start="tomorrow")}, "ISO 8601"),
        ({"meetings": meeting_with(end="2026-06-15T17:00:00-06:00")}, "precede"),
        ({"meetings": meeting_with(title="   ")}, "empty"),
        ({"meetings": meeting_with(agenda=[{"title": "x", "bill": "HB 42"}])}, "bill number"),
        ({"meetings": meeting_with(agenda="not a list")}, "list"),
        ({"meetings": SNAPSHOT["meetings"] + [SNAPSHOT["meetings"][0]]}, "duplicate meeting"),
        ({"bills": bill_with(number="HB42")}, "bill number"),
        ({"bills": bill_with(session="26")}, "four-digit"),
        ({"bills": bill_with(source_url="https://www.tetoncountywy.gov/x")}, "wyoleg.gov"),
        ({"bills": bill_with(actions=[{"date": "2026-13-01", "action": "x"}])}, "ISO date"),
        ({"bills": bill_with(actions=["Introduced"])}, "mapping"),
        ({"bills": SNAPSHOT["bills"] + [SNAPSHOT["bills"][0]]}, "duplicate bill"),
        ({"generated_at": None}, "generated_at"),
        ({"site_url": "ftp://portal.example.org/"}, "site_url"),
    ],
)
def test_invalid_snapshots_are_rejected(changes, message):
    with pytest.raises(ValueError, match=message):
        build(**changes)


def test_snapshot_must_be_a_mapping():
    with pytest.raises(ValueError, match="snapshot"):
        build_wyoming_state_portal(["not", "a", "mapping"])


def test_input_snapshot_is_not_mutated():
    snapshot = copy.deepcopy(SNAPSHOT)
    build_wyoming_state_portal(snapshot)
    assert snapshot == SNAPSHOT
