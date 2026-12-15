"""The nightly backup of Blue's memory (scripts/backup_blue.py).

Every test builds a small fake repo in a temporary folder: nothing here reads
or writes the real data/ folder or the real backup destinations.
"""

import datetime as dt
import importlib.util
import json
import sqlite3
import zipfile
from pathlib import Path

import pytest

import run

_SPEC = importlib.util.spec_from_file_location(
    "backup_blue", Path(__file__).resolve().parent.parent / "scripts" / "backup_blue.py")
backup = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(backup)

NOW = dt.datetime(2026, 12, 15, 3, 30, 0)


def _db(path, rows=("remember the milk",), wal=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    if wal:
        conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE IF NOT EXISTS facts (text TEXT)")
    conn.executemany("INSERT INTO facts VALUES (?)", [(r,) for r in rows])
    conn.commit()
    return conn


def _write(path, text="{}"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    data = root / "data"
    _db(data / "enhanced_memory.db").close()
    _db(data / "bluejspace" / "continuity.db").close()
    _write(data / "blue_profile.json", '{"profile": "curious"}')
    _write(data / "place.json", '{"city": "somewhere"}')
    (data / "visual_refs").mkdir(parents=True)
    (data / "visual_refs" / "face.jpg").write_bytes(b"\xff\xd8jpeg")
    _write(root / "document_index.json", '{"documents": []}')
    # Everything below must stay out of the backup.
    _db(data / "facebook_oauth.db").close()
    _write(data / "facebook_config.json", '{"secret": "x"}')
    _db(data / "enhanced_memory.backup-2026-09-23.db").close()
    _db(data / "chromadb" / "chroma.sqlite3").close()
    _db(data / "chromadb.backup-2026-10-06" / "chroma.db").close()
    _db(data / "corrupt-documents-20260704" / "x.db").close()
    (data / "models").mkdir()
    (data / "models" / "face.onnx").write_bytes(b"model")
    (data / "last_stt.wav").write_bytes(b"RIFF")
    _write(root / "gmail_token.pickle", "token")
    _write(root / ".blue_password", "pw")
    return root


def _dest(tmp_path, name="dest", **keep):
    return [{"path": tmp_path / name, "keep_daily": keep.get("daily", 14),
             "keep_monthly": keep.get("monthly", 12)}]


def _names(zip_path):
    with zipfile.ZipFile(zip_path) as zf:
        return set(zf.namelist())


def test_memory_and_settings_go_in_and_secrets_and_rebuildables_stay_out(repo):
    databases, files = backup.collect_sources(repo)
    got = {p.as_posix() for p in databases + files}
    assert got == {
        "data/enhanced_memory.db", "data/bluejspace/continuity.db",
        "data/blue_profile.json", "data/place.json",
        "data/visual_refs/face.jpg", "document_index.json",
    }


def test_a_backup_holds_the_memory_and_says_what_it_holds(repo, tmp_path):
    status = backup.run_backup(repo, _dest(tmp_path), now=NOW)
    assert status["ok"], status
    zip_path = tmp_path / "dest" / "blue-backup-2026-12-15_033000.zip"
    assert "data/enhanced_memory.db" in _names(zip_path)
    assert "manifest.json" in _names(zip_path)
    with zipfile.ZipFile(zip_path) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        out = tmp_path / "restored.db"
        out.write_bytes(zf.read("data/enhanced_memory.db"))
    assert {f["check"] for f in manifest["files"]} == {"ok"}
    rows = sqlite3.connect(str(out)).execute("SELECT text FROM facts").fetchall()
    assert rows == [("remember the milk",)]
    assert backup.verify_zip(zip_path, deep=True) == []


def test_a_database_being_written_is_copied_with_what_it_committed(repo, tmp_path):
    # The server keeps its databases open in WAL mode; committed rows that are
    # still only in the -wal file must be in the copy.
    live = _db(repo / "data" / "chat_transcripts.db", rows=("hello",), wal=True)
    live.execute("INSERT INTO facts VALUES ('still in the wal')")
    live.commit()
    try:
        status = backup.run_backup(repo, _dest(tmp_path), now=NOW)
    finally:
        live.close()
    assert status["ok"], status
    with zipfile.ZipFile(tmp_path / "dest" / "blue-backup-2026-12-15_033000.zip") as zf:
        out = tmp_path / "chat.db"
        out.write_bytes(zf.read("data/chat_transcripts.db"))
    rows = {r[0] for r in sqlite3.connect(str(out)).execute("SELECT text FROM facts")}
    assert rows == {"hello", "still in the wal"}


def test_every_destination_gets_its_own_copy(repo, tmp_path):
    dests = _dest(tmp_path, "local") + _dest(tmp_path, "cloud")
    status = backup.run_backup(repo, dests, now=NOW)
    assert status["ok"]
    for name in ("local", "cloud"):
        assert (tmp_path / name / "blue-backup-2026-12-15_033000.zip").is_file()
    assert [d["ok"] for d in status["destinations"]] == [True, True]


def test_the_outcome_is_recorded_for_the_startup_report(repo, tmp_path):
    backup.run_backup(repo, _dest(tmp_path), now=NOW)
    status = json.loads((repo / "data" / "last_backup.json").read_text("utf-8"))
    assert status["ok"] and status["databases"] == 2 and status["files"] == 4
    log = (repo / "data" / "logs" / "backup.log").read_text("utf-8")
    assert "OK blue-backup-2026-12-15_033000.zip" in log


def test_a_file_left_full_of_nul_bytes_is_reported(repo, tmp_path):
    (repo / "data" / "place.json").write_bytes(b"\x00" * 64)
    status = backup.run_backup(repo, _dest(tmp_path), now=NOW)
    assert not status["ok"]
    assert any("place.json" in p and "NUL" in p for p in status["problems"])


def test_a_damaged_database_is_reported_and_the_rest_still_saved(repo, tmp_path):
    (repo / "data" / "visual_memory.db").write_bytes(b"this is not a database" * 50)
    status = backup.run_backup(repo, _dest(tmp_path), now=NOW)
    assert not status["ok"]
    assert any("visual_memory.db" in p for p in status["problems"])
    names = _names(tmp_path / "dest" / "blue-backup-2026-12-15_033000.zip")
    assert "data/enhanced_memory.db" in names


def _fake_backups(folder, stamps):
    folder.mkdir(parents=True, exist_ok=True)
    for s in stamps:
        (folder / f"blue-backup-{s.strftime(backup.STAMP_FORMAT)}.zip").write_bytes(b"x")


def test_old_backups_are_rotated_out(repo, tmp_path):
    folder = tmp_path / "dest"
    old = [NOW - dt.timedelta(days=d) for d in range(1, 30)]
    _fake_backups(folder, old)
    (folder / "holiday-photos.zip").write_bytes(b"not ours")
    status = backup.run_backup(repo, _dest(tmp_path, daily=7, monthly=2), now=NOW)
    assert status["ok"]
    kept = sorted(s for s, _ in backup.backups_in(folder))
    # Tonight's and the six days before it, plus the first of this month and
    # of last month.
    assert len(kept) == 9
    assert NOW in kept
    assert dt.datetime(2026, 11, 16, 3, 30) in kept
    assert dt.datetime(2026, 12, 1, 3, 30) in kept
    assert (folder / "holiday-photos.zip").is_file(), "only our own files are touched"


def test_a_run_that_found_a_problem_deletes_nothing(repo, tmp_path):
    folder = tmp_path / "dest"
    old = [NOW - dt.timedelta(days=d) for d in range(1, 30)]
    _fake_backups(folder, old)
    (repo / "data" / "place.json").write_bytes(b"\x00" * 64)
    backup.run_backup(repo, _dest(tmp_path, daily=7, monthly=2), now=NOW)
    assert len(backup.backups_in(folder)) == 30


def test_days_with_a_backup_count_not_calendar_days():
    # The PC was off for three weeks: the last copies before that are kept.
    stamps = [dt.datetime(2026, 11, d, 3, 30) for d in (1, 2, 3)] + [NOW]
    keep = backup.stamps_to_keep(stamps, keep_daily=3, keep_monthly=0)
    assert keep == {NOW, dt.datetime(2026, 11, 3, 3, 30), dt.datetime(2026, 11, 2, 3, 30)}


def test_verify_finds_a_file_that_changed_inside_the_zip(repo, tmp_path):
    backup.run_backup(repo, _dest(tmp_path), now=NOW)
    good = tmp_path / "dest" / "blue-backup-2026-12-15_033000.zip"
    bad = tmp_path / "tampered.zip"
    with zipfile.ZipFile(good) as src, zipfile.ZipFile(bad, "w") as dst:
        for name in src.namelist():
            data = src.read(name)
            dst.writestr(name, b'{"profile": "changed"}' if name.endswith("blue_profile.json") else data)
    assert any("blue_profile.json" in p for p in backup.verify_zip(bad))


# --- the line run.py prints at start-up ---------------------------------------

def _status(tmp_path, **fields):
    status = {"finished_at": "2026-12-15T03:30:12", "ok": True, "problems": [],
              "destinations": [{"path": "a", "ok": True}, {"path": "b", "ok": True}]}
    status.update(fields)
    path = tmp_path / "last_backup.json"
    path.write_text(json.dumps(status), encoding="utf-8")
    return path


def test_startup_says_when_the_last_backup_ran(tmp_path):
    line = run.backup_status_line(_status(tmp_path), now=NOW + dt.timedelta(hours=9))
    assert "✅" in line and "2026-12-15 03:30" in line and "2 places" in line


def test_startup_warns_when_the_nightly_task_has_stopped(tmp_path):
    line = run.backup_status_line(_status(tmp_path), now=NOW + dt.timedelta(days=4, hours=1))
    assert "⚠️" in line and "4 days old" in line


def test_startup_names_the_problem_of_a_failed_backup(tmp_path):
    path = _status(tmp_path, ok=False, problems=["data/place.json: contains NUL bytes"])
    line = run.backup_status_line(path, now=NOW)
    assert "❌" in line and "place.json" in line


def test_startup_says_when_there_has_never_been_one(tmp_path):
    line = run.backup_status_line(tmp_path / "missing.json", now=NOW)
    assert "none yet" in line
