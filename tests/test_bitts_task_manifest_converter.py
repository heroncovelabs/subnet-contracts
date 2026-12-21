import pytest

from subnet_contracts.bitts_task_manifest_converter import (
    ManifestError,
    convert_manifest,
    render_markdown,
)

M = {
    "name": " Login ",
    "steps": [
        {"action": "open", "target": "/login"},
        {"action": "type", "target": "#user", "value": "demo"},
        {"action": "click", "target": "#go"},
        {"action": "assert_text", "target": "h1", "value": "Hi"},
        {"action": "assert_visible", "target": "#nav"},
        {"action": "assert_hidden", "target": "#err"},
        {"action": "assert_url", "target": "/home"},
    ],
}


def test_convert_ids_and_order():
    cs = convert_manifest(M)
    assert [c.id for c in cs] == [f"C{i}" for i in range(1, 8)]
    assert cs[1].text == "Typing 'demo' into #user succeeds."
    assert cs[3].text == "h1 shows the text 'Hi'."
    assert convert_manifest(M) == cs


def test_markdown():
    md = render_markdown(M)
    assert md.startswith("# Graded criteria: Login\n")
    assert "- [ ] C3: Clicking #go succeeds." in md
    assert md.endswith("The Ormas team\n")


@pytest.mark.parametrize(
    "bad",
    [
        None,
        {},
        {"name": "", "steps": [{"action": "open", "target": "/"}]},
        {"name": "x", "steps": []},
        {"name": "x", "steps": "open"},
        {"name": "x", "steps": ["open"]},
        {"name": "x", "steps": [{"action": "hover", "target": "a"}]},
        {"name": "x", "steps": [{"action": "open"}]},
        {"name": "x", "steps": [{"action": "open", "target": " "}]},
        {"name": "x", "steps": [{"action": "type", "target": "a"}]},
        {"name": "x", "steps": [{"action": 3, "target": "a"}]},
    ],
)
def test_invalid(bad):
    with pytest.raises(ManifestError):
        convert_manifest(bad)
