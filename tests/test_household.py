"""Household settings: data/household.json, read by blue/household.py.

The suite runs with tests/household.json (conftest.py). These tests point
BLUE_HOUSEHOLD_FILE at files of their own in tmp_path.
"""

import json
import re
from pathlib import Path

import pytest

from blue import household

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture
def settings(monkeypatch, tmp_path):
    path = tmp_path / "household.json"
    monkeypatch.setenv("BLUE_HOUSEHOLD_FILE", str(path))

    def write(**values):
        path.write_text(json.dumps(values), encoding="utf-8")
        # mtime alone can miss two writes in the same tick
        household._cache["data"] = None
    yield write
    household._cache["data"] = None


def test_no_file_trusts_nobody_and_says_so(settings):
    assert household.owner_emails() == set()
    assert household.blue_email() == "" and household.bcc_email() == ""
    assert household.get("tailscale_ip_owner") == {}
    assert household.lan_access() is True
    assert "missing" in household.summary()


def test_the_file_is_read(settings):
    settings(owner_emails=["Me@Example.com ", "work@example.org"],
             bcc_email="me@example.com", tailscale_ip_owner={"100.64.0.5": "Kid"})
    assert household.owner_emails() == {"me@example.com", "work@example.org"}
    assert household.reminder_email() == "me@example.com"   # falls back to the BCC
    assert household.get("tailscale_ip_owner") == {"100.64.0.5": "Kid"}
    line = household.summary()
    assert "2 owner address(es), 1 named device(s)" in line
    assert "example" not in line


def test_the_environment_still_wins(settings, monkeypatch):
    settings(owner_emails=["me@example.com"], blue_email="robot@example.com",
             reminder_email="me@example.com", lan_access=True)
    monkeypatch.setenv("BLUE_OWNER_EMAILS", "other@example.com")
    monkeypatch.setenv("BLUE_OWN_EMAIL", "robot2@example.com")
    monkeypatch.setenv("BLUE_REMINDER_EMAIL", "")
    monkeypatch.setenv("BLUE_LAN_ACCESS", "0")
    assert household.owner_emails() == {"other@example.com"}
    assert household.blue_email() == "robot2@example.com"
    assert household.reminder_email() == ""          # '' switches reminders off
    assert household.lan_access() is False


def test_a_wrong_type_or_unknown_key_is_ignored(settings):
    settings(owner_emails="me@example.com", lan_access="no", surprise=1)
    assert household.owner_emails() == set()
    assert household.lan_access() is True
    assert "surprise" not in household.load()


def test_a_broken_file_is_reported_not_raised(settings, tmp_path):
    (tmp_path / "household.json").write_text("{not json", encoding="utf-8")
    household._cache["data"] = None
    assert household.owner_emails() == set()
    assert "unreadable" in household.summary()


def test_the_suite_runs_with_its_own_made_up_household():
    import bluetools as bt
    assert Path(household.path()) == REPO / "tests" / "household.json"
    assert bt.BLUE_OWNER_ADDRESSES == {"owner1905@gmail.com", "owner@yorku.ca",
                                       "owner@wlu.ca"}
    assert bt._TAILSCALE_IP_OWNER == {"100.71.1.9": "Vilda"}


def test_extra_private_names_reach_the_duet_filter():
    from blue.server.routes import duet
    assert "Zephyrine" in duet._DUET_PRIVATE_NAMES      # from tests/household.json
    assert duet._duet_family_ref("Zephyrine came over for dinner")
    assert "Athena" in duet._DUET_PRIVATE_NAMES


def test_the_chat_page_takes_its_secure_address_from_the_settings():
    import bluetools as bt
    with bt.app.test_request_context("/chat"):
        html = bt._render_chat_page("blue").get_data(as_text=True)
    assert '"secureUrl": "https://pc.example-tailnet.ts.net/chat"' in html
    from blue.server.static import read_static_asset
    assert "ts.net" not in read_static_asset("js", "chat.js")


ADDRESS = re.compile(r"[\w.+-]+@(?:gmail\.com|yorku\.ca|wlu\.ca)\b", re.I)
APP_FILES = [p for p in REPO.glob("*.py") if p.name != "conftest.py"] + \
    list((REPO / "blue").rglob("*.py"))


def test_no_real_address_is_written_into_the_code():
    """Addresses belong in data/household.json. Examples in comments use
    owner@ or alex@ placeholders."""
    found = []
    for path in APP_FILES:
        for match in ADDRESS.finditer(path.read_text(encoding="utf-8")):
            local = match.group(0).split("@")[0].lower()
            if local not in ("owner", "alex", "attacker", "someone", "you"):
                found.append(f"{path.relative_to(REPO)}: {match.group(0)}")
    assert not found, found
