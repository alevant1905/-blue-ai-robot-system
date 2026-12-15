#!/usr/bin/env python3
"""Nightly backup of Blue's memory.

What it saves (Blue's memory and settings under data/):
  - every live SQLite database, copied with SQLite's own backup API (safe while
    the server is writing to it) and integrity-checked afterwards: the main
    memory (enhanced_memory.db), each robot's J-space journal
    (*space/continuity.db), chat transcripts, visual memory, reminders...
  - the JSON state files: self-profiles, place, heads and calibration, voices,
    the Speed settings, duet reading digests, the undo logs of past cleanups.
  - the face reference photos (data/visual_refs) and the library index
    (document_index.json at the repo root).

What it leaves out:
  - secrets: the Facebook token store and app config. (Gmail tokens, the
    access password, the session key and the Hue key live outside data/ and
    are never looked at.) They come back by signing in again, and a backup
    that goes to a cloud folder should not carry them.
  - what is rebuilt or downloaded: ChromaDB (re-indexed from the documents and
    the memory database), the face models, logs, the last voice recording.
  - the hand-made copies already in data/ (*backup*, *.bak*, *broken*, *corrupt*).
  - the documents themselves and the camera captures.

Where it goes: the destinations in data/backup_config.json, for example
    {"destinations": [
        {"path": "C:/Users/me/BlueBackups", "keep_daily": 14, "keep_monthly": 12},
        {"path": "C:/Users/me/OneDrive/BlueBackups", "keep_daily": 7, "keep_monthly": 6}]}
Without that file: ~/BlueBackups, 14 daily and 12 monthly.

Each run writes one zip, blue-backup-YYYY-MM-DD_HHMMSS.zip, holding the files
at their paths under the repo plus a manifest.json (every file, its size,
sha256 and the result of its check). Each destination then keeps its newest
backup from each of the last `keep_daily` days that have one, and the first
backup of each of the last `keep_monthly` months; older ones are deleted. A
run that found a problem (a database failing its integrity check, a JSON file
that no longer parses) deletes nothing: if the live memory has gone bad, the
last good copies must not be rotated away by copies of the bad one.

The outcome goes to data/last_backup.json (run.py reports it at start-up) and
one line per run to data/logs/backup.log.

Usage:
    python scripts/backup_blue.py               back up now
    python scripts/backup_blue.py --verify ZIP  check a backup: the zip is intact,
                                                matches its manifest, and every
                                                database passes integrity_check
    python scripts/backup_blue.py --list        list the backups at each destination

Restoring, with Blue stopped: run --verify on the backup, unzip it somewhere,
and copy the files you need back to the same paths under the repo (the zip
holds them as data/... and document_index.json).

Standard library only, so Task Scheduler can run it with any Python.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import socket
import sqlite3
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

REPO = Path(__file__).resolve().parent.parent
NAME_PREFIX = "blue-backup-"
STAMP_FORMAT = "%Y-%m-%d_%H%M%S"
DEFAULT_KEEP_DAILY = 14
DEFAULT_KEEP_MONTHLY = 12

# Secrets that live in data/. Never copied.
SECRET_NAMES = {"facebook_config.json", "facebook_oauth.db"}
# Rebuilt or downloaded, or not memory at all.
SKIP_DIRS = {"chromadb", "models", "logs", "__pycache__"}
SKIP_DIR_PREFIXES = ("chromadb", "corrupt-")
SKIP_FILES = {"last_stt.json", "last_stt.wav", "last_backup.json", "__none__.json"}
# The hand-made copies already sitting in data/.
HANDMADE_MARKERS = ("backup", ".bak", "broken", "corrupt")
SQLITE_SIDE_FILES = ("-wal", "-shm", "-journal")


def _data(repo: Path) -> Path:
    return repo / "data"


def status_path(repo: Path = REPO) -> Path:
    return _data(repo) / "last_backup.json"


def collect_sources(repo: Path = REPO) -> Tuple[List[Path], List[Path]]:
    """(databases, other files) to back up, as paths relative to the repo.

    Found by looking, not listed by hand, so a database added later is backed
    up without anyone remembering to add it here.
    """
    data = _data(repo)
    databases: List[Path] = []
    files: List[Path] = []
    if data.is_dir():
        for path in sorted(data.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(repo)
            folders = rel.parts[1:-1]
            if any(f in SKIP_DIRS or f.startswith(SKIP_DIR_PREFIXES) for f in folders):
                continue
            name = path.name.lower()
            if (name in SECRET_NAMES or name in SKIP_FILES
                    or any(m in name for m in HANDMADE_MARKERS)
                    or name.endswith(SQLITE_SIDE_FILES)):
                continue
            if path.suffix.lower() == ".db":
                databases.append(rel)
            elif path.suffix.lower() == ".json" or "visual_refs" in folders:
                files.append(rel)
    index = repo / "document_index.json"
    if index.is_file():
        files.append(index.relative_to(repo))
    return databases, files


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _integrity(db_path: Path) -> str:
    """'ok', or what SQLite says is wrong."""
    conn = sqlite3.connect(str(db_path))
    try:
        rows = [r[0] for r in conn.execute("PRAGMA integrity_check").fetchall()]
    finally:
        conn.close()
    return "ok" if rows == ["ok"] else "; ".join(str(r) for r in rows[:5])


def copy_database(src: Path, dst: Path) -> str:
    """Copy a live database consistently, then check the copy.

    SQLite's backup API reads a consistent snapshot while the server keeps
    writing, WAL contents included; a plain file copy can catch a database
    half-written. Opened read-only, so the backup can never change the source.
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    for read_only in (True, False):
        if read_only:
            source = sqlite3.connect(src.resolve().as_uri() + "?mode=ro",
                                     uri=True, timeout=30)
        else:
            source = sqlite3.connect(str(src), timeout=30)
        try:
            target = sqlite3.connect(str(dst))
            try:
                source.backup(target)
            finally:
                target.close()
            break
        except sqlite3.OperationalError:
            # A WAL database whose -shm is missing cannot be read read-only;
            # the plain connection below only reads too.
            if not read_only:
                raise
            dst.unlink(missing_ok=True)
        finally:
            source.close()
    return _integrity(dst)


def _json_check(path: Path) -> str:
    """'ok', or why the file is not the JSON it should be.

    A hard reboot once left files full of NUL bytes (2026); this is the check
    that would have said so the next night.
    """
    try:
        raw = path.read_bytes()
    except OSError as e:
        return f"unreadable: {e}"
    if b"\x00" in raw:
        return "contains NUL bytes"
    try:
        json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as e:
        return f"does not parse: {e}"
    return "ok"


def build_backup(repo: Path, out_zip: Path, now: dt.datetime) -> Dict:
    """Snapshot everything into out_zip. Returns the manifest."""
    databases, files = collect_sources(repo)
    entries: List[Dict] = []
    problems: List[str] = []
    with tempfile.TemporaryDirectory(prefix="blue-backup-") as tmp_name:
        tmp = Path(tmp_name)
        for rel in databases:
            dst = tmp / rel
            try:
                check = copy_database(repo / rel, dst)
            except Exception as e:  # one bad database must not stop the rest
                problems.append(f"{rel.as_posix()}: could not copy ({e})")
                continue
            if check != "ok":
                problems.append(f"{rel.as_posix()}: integrity check failed ({check})")
            entries.append({"path": rel.as_posix(), "kind": "database",
                            "bytes": dst.stat().st_size, "sha256": _sha256(dst),
                            "check": check})
        for rel in files:
            dst = tmp / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(repo / rel, dst)
            except OSError as e:
                problems.append(f"{rel.as_posix()}: could not copy ({e})")
                continue
            check = _json_check(dst) if rel.suffix.lower() == ".json" else "ok"
            if check != "ok":
                problems.append(f"{rel.as_posix()}: {check}")
            entries.append({"path": rel.as_posix(), "kind": "file",
                            "bytes": dst.stat().st_size, "sha256": _sha256(dst),
                            "check": check})
        manifest = {
            "created_at": now.isoformat(timespec="seconds"),
            "host": socket.gethostname(),
            "repo": str(repo),
            "files": entries,
            "problems": problems,
        }
        out_zip.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for entry in entries:
                zf.write(tmp / entry["path"], entry["path"])
            zf.writestr("manifest.json", json.dumps(manifest, indent=2))
    return manifest


def verify_zip(zip_path: Path, deep: bool = False) -> List[str]:
    """Problems with a backup zip; empty when it is sound.

    Always: the zip's own checksums and every file against the manifest.
    `deep` also runs integrity_check on every database in it.
    """
    problems: List[str] = []
    try:
        with zipfile.ZipFile(zip_path) as zf:
            bad = zf.testzip()
            if bad:
                return [f"{bad}: damaged inside the zip"]
            try:
                manifest = json.loads(zf.read("manifest.json"))
            except KeyError:
                return ["no manifest.json"]
            names = set(zf.namelist())
            with tempfile.TemporaryDirectory(prefix="blue-verify-") as tmp_name:
                tmp = Path(tmp_name)
                for entry in manifest.get("files", []):
                    path = entry["path"]
                    if path not in names:
                        problems.append(f"{path}: listed but missing")
                        continue
                    data = zf.read(path)
                    if hashlib.sha256(data).hexdigest() != entry.get("sha256"):
                        problems.append(f"{path}: does not match its checksum")
                        continue
                    if deep and entry.get("kind") == "database":
                        out = tmp / Path(path).name
                        out.write_bytes(data)
                        check = _integrity(out)
                        if check != "ok":
                            problems.append(f"{path}: integrity check failed ({check})")
    except (OSError, zipfile.BadZipFile) as e:
        problems.append(f"cannot read the zip: {e}")
    return problems


def _stamp_of(path: Path) -> Optional[dt.datetime]:
    if not (path.name.startswith(NAME_PREFIX) and path.suffix == ".zip"):
        return None
    try:
        return dt.datetime.strptime(path.stem[len(NAME_PREFIX):], STAMP_FORMAT)
    except ValueError:
        return None


def backups_in(folder: Path) -> List[Tuple[dt.datetime, Path]]:
    found = []
    if folder.is_dir():
        for path in folder.iterdir():
            stamp = _stamp_of(path)
            if stamp and path.is_file():
                found.append((stamp, path))
    return sorted(found)


def stamps_to_keep(stamps: Iterable[dt.datetime], keep_daily: int,
                   keep_monthly: int) -> Set[dt.datetime]:
    """The newest backup of each of the last `keep_daily` days that have one,
    and the first of each of the last `keep_monthly` months.

    Days that have a backup, not calendar days: after a week with the PC off,
    the last good copies are still all there.
    """
    stamps = list(stamps)
    newest_by_day: Dict[dt.date, dt.datetime] = {}
    first_by_month: Dict[Tuple[int, int], dt.datetime] = {}
    for s in stamps:
        day = s.date()
        if day not in newest_by_day or s > newest_by_day[day]:
            newest_by_day[day] = s
        month = (s.year, s.month)
        if month not in first_by_month or s < first_by_month[month]:
            first_by_month[month] = s
    keep = {newest_by_day[d] for d in sorted(newest_by_day, reverse=True)[:max(keep_daily, 0)]}
    keep |= {first_by_month[m] for m in sorted(first_by_month, reverse=True)[:max(keep_monthly, 0)]}
    return keep


def prune(folder: Path, keep_daily: int, keep_monthly: int) -> List[Path]:
    """Delete this folder's backups that fall outside the retention. Only
    files named like our own backups are ever considered."""
    found = backups_in(folder)
    keep = stamps_to_keep((s for s, _ in found), keep_daily, keep_monthly)
    deleted = []
    for stamp, path in found:
        if stamp not in keep:
            path.unlink()
            deleted.append(path)
    # A copy interrupted part-way leaves a .partial behind.
    for leftover in folder.glob(NAME_PREFIX + "*.zip.partial"):
        try:
            leftover.unlink()
        except OSError:
            pass
    return deleted


def load_destinations(repo: Path = REPO) -> List[Dict]:
    config = _data(repo) / "backup_config.json"
    if config.is_file():
        raw = json.loads(config.read_text(encoding="utf-8-sig"))
        dests = raw.get("destinations") or []
    else:
        dests = [{"path": str(Path.home() / "BlueBackups")}]
    out = []
    for d in dests:
        out.append({
            "path": Path(os.path.expandvars(os.path.expanduser(str(d["path"])))),
            "keep_daily": int(d.get("keep_daily", DEFAULT_KEEP_DAILY)),
            "keep_monthly": int(d.get("keep_monthly", DEFAULT_KEEP_MONTHLY)),
        })
    return out


def _write_status(repo: Path, status: Dict) -> None:
    path = status_path(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(status, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _log(repo: Path, line: str) -> None:
    log = _data(repo) / "logs" / "backup.log"
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def run_backup(repo: Path = REPO, destinations: Optional[List[Dict]] = None,
               now: Optional[dt.datetime] = None) -> Dict:
    """Back up once to every destination. Returns the status it recorded."""
    now = now or dt.datetime.now()
    destinations = destinations if destinations is not None else load_destinations(repo)
    name = f"{NAME_PREFIX}{now.strftime(STAMP_FORMAT)}.zip"
    status: Dict = {"finished_at": None, "ok": False, "file": name, "bytes": 0,
                    "databases": 0, "files": 0, "problems": [], "destinations": []}
    with tempfile.TemporaryDirectory(prefix="blue-backup-out-") as out_name:
        built = Path(out_name) / name
        try:
            manifest = build_backup(repo, built, now)
        except Exception as e:
            status["problems"].append(f"could not build the backup: {e}")
            manifest = None
        if manifest is not None:
            status["bytes"] = built.stat().st_size
            status["databases"] = sum(1 for f in manifest["files"] if f["kind"] == "database")
            status["files"] = len(manifest["files"]) - status["databases"]
            status["problems"].extend(manifest["problems"])
            for dest in destinations:
                folder = dest["path"]
                outcome = {"path": str(folder), "ok": False, "error": "", "deleted": 0}
                try:
                    folder.mkdir(parents=True, exist_ok=True)
                    partial = folder / (name + ".partial")
                    shutil.copyfile(built, partial)
                    os.replace(partial, folder / name)
                    bad = verify_zip(folder / name)
                    if bad:
                        outcome["error"] = "; ".join(bad[:3])
                    else:
                        outcome["ok"] = True
                        # Nothing is rotated away by a run that found a problem.
                        if not status["problems"]:
                            outcome["deleted"] = len(prune(
                                folder, dest["keep_daily"], dest["keep_monthly"]))
                except Exception as e:
                    outcome["error"] = str(e)
                status["destinations"].append(outcome)
    status["ok"] = bool(status["destinations"]) and all(
        d["ok"] for d in status["destinations"]) and not status["problems"]
    status["finished_at"] = dt.datetime.now().isoformat(timespec="seconds")
    _write_status(repo, status)
    places = ", ".join(
        d["path"] + (" OK" if d["ok"] else f" FAILED ({d['error']})")
        for d in status["destinations"]) or "nowhere"
    _log(repo, f"{status['finished_at']} {'OK' if status['ok'] else 'PROBLEM'} "
               f"{name} {status['bytes']} bytes, {status['databases']} databases, "
               f"{status['files']} files -> {places}"
               + (f" | problems: {'; '.join(status['problems'])}" if status["problems"] else ""))
    return status


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Back up Blue's memory.")
    parser.add_argument("--verify", metavar="ZIP", help="check one backup and exit")
    parser.add_argument("--list", action="store_true", help="list backups and exit")
    args = parser.parse_args(argv)

    if args.verify:
        problems = verify_zip(Path(args.verify), deep=True)
        for p in problems:
            print("PROBLEM", p)
        print("OK" if not problems else f"{len(problems)} problem(s)")
        return 0 if not problems else 1
    if args.list:
        for dest in load_destinations(REPO):
            found = backups_in(dest["path"])
            print(f"{dest['path']}: {len(found)} backup(s)")
            for stamp, path in found:
                print(f"   {path.name}  {path.stat().st_size // 1024} KB")
        return 0

    status = run_backup(REPO)
    print(json.dumps(status, indent=2))
    return 0 if status["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
