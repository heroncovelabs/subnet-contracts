import pytest

from subnet_contracts.sunlight.remote_access_extractor import (
    DialIn,
    Livestream,
    MeetingLink,
    RemoteAccess,
    extract_remote_access,
)

ZOOM_NOTICE = """\
CITY COUNCIL REGULAR MEETING
Tuesday, March 3, 2026 at 6:00 p.m.

Members of the public may attend remotely via Zoom:
https://cityofexample.zoom.us/j/81234567890?pwd=abc123.
Meeting ID: 812 3456 7890
Passcode: 482913

Dial by your location
    +1 669 900 6833 US (San Jose)
    +1 253 215 8782 US (Tacoma)
One tap mobile: +16699006833,,81234567890#

The meeting will be livestreamed at https://www.youtube.com/@CityOfExample/live and
broadcast on Channel 26.

To speak during public comment, sign up at https://cityofexample.gov/speak by 4:00 p.m.
on the day of the meeting. Written comments may be emailed to Clerk@CityOfExample.gov.
For general questions call the Clerk's office at (555) 123-4567.
"""


def test_zoom_notice_happy_path():
    result = extract_remote_access(ZOOM_NOTICE)

    assert result.meeting_links == (
        MeetingLink(
            platform="zoom",
            url="https://cityofexample.zoom.us/j/81234567890?pwd=abc123",
            meeting_id="81234567890",
        ),
    )
    assert result.livestreams == (
        Livestream(platform="youtube", url="https://www.youtube.com/@CityOfExample/live"),
    )
    assert result.dial_ins == (
        DialIn(number="+16699006833", toll_free=False),
        DialIn(number="+12532158782", toll_free=False),
    )
    assert result.meeting_ids == ("81234567890",)
    assert result.passcodes == ("482913",)
    assert result.comment_instructions == (
        "To speak during public comment, sign up at https://cityofexample.gov/speak by 4:00 p.m. "
        "on the day of the meeting.",
        "Written comments may be emailed to Clerk@CityOfExample.gov.",
    )
    assert result.comment_signup_urls == ("https://cityofexample.gov/speak",)
    assert result.comment_emails == ("clerk@cityofexample.gov",)
    assert result.has_remote_access is True


def test_webex_notice_with_toll_free_dial_in_and_access_code():
    notice = (
        "Join the WebEx meeting: https://countyofexample.webex.com/countyofexample/j.php?MTID=m1a2b3c\n"
        "Join by phone: 1-844-621-3956 (toll free) or 415.655.0001\n"
        "Access code: 2486 123 4567\n"
        "Meeting password: Board2026\n"
    )
    result = extract_remote_access(notice)

    assert result.meeting_links == (
        MeetingLink(
            platform="webex",
            url="https://countyofexample.webex.com/countyofexample/j.php?MTID=m1a2b3c",
            meeting_id=None,
        ),
    )
    assert result.dial_ins == (
        DialIn(number="+18446213956", toll_free=True),
        DialIn(number="+14156550001", toll_free=False),
    )
    assert result.meeting_ids == ("24861234567",)
    assert result.passcodes == ("Board2026",)
    assert result.livestreams == ()


def test_zoomgov_and_bare_www_urls_are_recognized():
    notice = "Webinar link: www.zoomgov.com/w/1601234567 (registration required)."
    result = extract_remote_access(notice)
    assert result.meeting_links == (
        MeetingLink(platform="zoom", url="https://www.zoomgov.com/w/1601234567", meeting_id="1601234567"),
    )
    assert result.meeting_ids == ("1601234567",)


def test_livestream_platforms_and_contextual_other_stream():
    notice = (
        "Watch on Facebook: https://www.facebook.com/CityOfExample/live\n"
        "Granicus archive: https://example.granicus.com/MediaPlayer.php?view_id=2\n"
        "The meeting will be streamed live at https://tv.example.gov/live.\n"
        "Agenda packet: https://example.gov/agenda.pdf\n"
    )
    result = extract_remote_access(notice)
    assert result.livestreams == (
        Livestream(platform="facebook", url="https://www.facebook.com/CityOfExample/live"),
        Livestream(platform="granicus", url="https://example.granicus.com/MediaPlayer.php?view_id=2"),
        Livestream(platform="other", url="https://tv.example.gov/live"),
    )
    assert result.meeting_links == ()
    assert result.has_remote_access is True


def test_phone_numbers_without_dial_context_are_ignored():
    notice = (
        "For questions contact the Clerk at 555-234-5678.\n"
        "Fax: +1 555 234 9999\n"
        "Dial-in fax line: 555-234-8888\n"
    )
    result = extract_remote_access(notice)
    assert result.dial_ins == ()
    assert result.has_remote_access is False


def test_dial_in_on_line_after_header_and_dedup():
    notice = "Audio only:\n(312) 626-6799\nDial (312) 626-6799 again if disconnected."
    result = extract_remote_access(notice)
    assert result.dial_ins == (DialIn(number="+13126266799", toll_free=False),)


def test_invalid_nanp_numbers_and_meeting_ids_are_not_phones():
    notice = "Dial in using meeting ID 123 4567 8901 or 012-345-6789."
    result = extract_remote_access(notice)
    assert result.dial_ins == ()
    assert result.meeting_ids == ("12345678901",)


def test_passcode_words_without_digits_are_ignored():
    result = extract_remote_access("A password is required to join. Passcode: none")
    assert result.passcodes == ()


def test_public_comment_variants():
    notice = (
        "Public Comment: Members of the public wishing to address the Board may submit a speaker card "
        "to the Clerk before the item is called.\n\n"
        "Remote speakers should raise your hand in Zoom or press *9 by phone.\n\n"
        "The Board will receive testimony.\n\n"
        "Online comment form: https://example.gov/forms/comment - public comments submitted there "
        "are posted to the record."
    )
    result = extract_remote_access(notice)
    assert result.comment_instructions == (
        "Public Comment: Members of the public wishing to address the Board may submit a speaker card "
        "to the Clerk before the item is called.",
        "Remote speakers should raise your hand in Zoom or press *9 by phone.",
        "Online comment form: https://example.gov/forms/comment - public comments submitted there "
        "are posted to the record.",
    )
    assert result.comment_signup_urls == ("https://example.gov/forms/comment",)
    assert result.comment_emails == ()


def test_meeting_url_in_comment_sentence_is_not_a_signup_url():
    notice = "To provide public comment, register at https://example.zoom.us/webinar/register/WN_abc."
    result = extract_remote_access(notice)
    assert result.meeting_links == (
        MeetingLink(platform="zoom", url="https://example.zoom.us/webinar/register/WN_abc"),
    )
    assert result.comment_signup_urls == ()
    assert len(result.comment_instructions) == 1


def test_html_notice_is_flattened_with_anchor_targets():
    notice = (
        "<html><head><style>p { color: red; }</style></head><body>"
        "<p>Join via <a href=\"https://example.zoom.us/j/91234567890\">Zoom</a></p>"
        "<p>Watch live on <a href='https://youtu.be/abcDEF'>YouTube</a></p>"
        "<p>Dial in:<br>+1&nbsp;929&nbsp;205&nbsp;6099</p>"
        "<p>To sign up for public comment email <a href=\"mailto:clerk@example.gov\">the clerk</a>.</p>"
        "</body></html>"
    )
    result = extract_remote_access(notice)
    assert result.meeting_links == (
        MeetingLink(platform="zoom", url="https://example.zoom.us/j/91234567890", meeting_id="91234567890"),
    )
    assert result.livestreams == (Livestream(platform="youtube", url="https://youtu.be/abcDEF"),)
    assert result.dial_ins == (DialIn(number="+19292056099", toll_free=False),)
    assert result.comment_emails == ("clerk@example.gov",)


def test_duplicate_urls_keep_first_appearance_order():
    notice = (
        "Webex: https://a.webex.com/meet/clerk\n"
        "Zoom: https://zoom.us/j/123456789\n"
        "Webex again: https://a.webex.com/meet/clerk.\n"
    )
    result = extract_remote_access(notice)
    assert [link.platform for link in result.meeting_links] == ["webex", "zoom"]


def test_crlf_input_matches_lf_input():
    assert extract_remote_access(ZOOM_NOTICE.replace("\n", "\r\n")) == extract_remote_access(ZOOM_NOTICE)


def test_lookalike_hosts_are_not_platforms():
    notice = "Join at https://zoom.us.evil.example/j/81234567890 or https://notwebex.com/meet"
    result = extract_remote_access(notice)
    assert result.meeting_links == ()


def test_empty_and_unrelated_notices():
    assert extract_remote_access("") == RemoteAccess()
    result = extract_remote_access("The Planning Commission meets in Room 101 at City Hall.")
    assert result == RemoteAccess()
    assert result.has_remote_access is False


def test_to_dict_is_plain_and_deterministic():
    first = extract_remote_access(ZOOM_NOTICE).to_dict()
    second = extract_remote_access(ZOOM_NOTICE).to_dict()
    assert first == second
    assert first["meeting_links"][0] == {
        "platform": "zoom",
        "url": "https://cityofexample.zoom.us/j/81234567890?pwd=abc123",
        "meeting_id": "81234567890",
    }
    assert first["dial_ins"][0] == {"number": "+16699006833", "toll_free": False}


@pytest.mark.parametrize("bad", [None, 42, b"notice", ["notice"]])
def test_non_string_input_raises_type_error(bad):
    with pytest.raises(TypeError):
        extract_remote_access(bad)
