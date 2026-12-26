"""Copy this machine's harness records into a new, dated snapshot folder.

    python3 -m hpai.snapshot --machine laptop [--dry-run]

Standard library only (Python 3.11 or later), so it runs as is on the Macs, the Linux box and the PC.
It never moves, deletes or changes a harness record. SQLite databases are copied
with SQLite's own backup call, so one that is in use still gives a sound copy;
SQLite may then update that database's -shm file, a scratch index with no records.
Every run makes a new folder; earlier snapshots are never changed.
"""

import argparse
import datetime
import fnmatch
import glob
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

CONFIG = Path(__file__).with_name("sources.json")
SQLITE_MAGIC = b"SQLite format 3\x00"
SIDECARS = ("-wal", "-shm", "-journal")
SPARE_BYTES = 2 * 1024**3


def appdata_dir(home, platform=sys.platform):
    if platform == "darwin":
        return home / "Library" / "Application Support"
    if platform == "win32":
        return Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
    return Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")


def local_appdata_dir(home, platform=sys.platform):
    if platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
    return appdata_dir(home, platform)


def default_root(home, platform=sys.platform):
    if platform == "darwin":
        return home / "Library" / "Application Support" / "human-prompts-ai" / "snapshots"
    if platform == "win32":
        return local_appdata_dir(home, platform) / "human-prompts-ai" / "snapshots"
    return home / ".local" / "share" / "human-prompts-ai" / "snapshots"


def long_path(path):
    """Windows refuses paths over 260 characters unless they carry this prefix."""
    text = os.path.abspath(path)
    if os.name == "nt" and not text.startswith("\\\\"):
        return "\\\\?\\" + text
    return text


def is_excluded(name, patterns):
    return any(fnmatch.fnmatch(name.lower(), p.lower()) for p in patterns)


def find_files(pattern, exclude, problems):
    """Every regular file that a configured path covers. Links are not followed."""
    found = []

    def failed(error):
        problems.append({"file": error.filename, "problem": "folder not read: %s" % error})

    for match in sorted(glob.glob(pattern, recursive=True, include_hidden=True)):
        if os.path.isdir(match):
            for folder, dirs, names in os.walk(long_path(match), onerror=failed):
                dirs.sort()
                found += [os.path.join(folder, n) for n in sorted(names)]
        else:
            found.append(long_path(match))
    return [f for f in found
            if os.path.isfile(f) and not os.path.islink(f)
            and not is_excluded(os.path.basename(f), exclude)]


def is_sqlite(path):
    with open(path, "rb") as fh:
        return fh.read(16) == SQLITE_MAGIC


def sidecar_owner(path):
    """The database that a -wal, -shm or -journal file belongs to, if there is one."""
    for suffix in SIDECARS:
        if path.endswith(suffix) and os.path.isfile(path[:-len(suffix)]):
            return path[:-len(suffix)]
    return None


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def open_would_add_files(path):
    """True if even a read-only open would create -wal or -shm files beside the database.

    SQLite does that for a database in WAL mode unless both files already exist.
    """
    with open(path, "rb") as fh:
        in_wal_mode = fh.read(20)[18:] == b"\x02\x02"
    return in_wal_mode and not all(os.path.exists(path + s) for s in ("-wal", "-shm"))


def file_state(path):
    st = os.stat(path)
    return st.st_size, st.st_mtime_ns


def backup_sqlite(src, dest):
    if not open_would_add_files(src):
        backup_open_database(src, dest)
        return
    # Nothing has it open, so copy the files and let SQLite open the copy instead.
    with tempfile.TemporaryDirectory(dir=os.path.dirname(dest)) as folder:
        twin = os.path.join(folder, "db")
        before = file_state(src)
        shutil.copyfile(src, twin)
        if os.path.exists(src + "-wal"):
            shutil.copyfile(src + "-wal", twin + "-wal")
        if file_state(src) != before:
            raise sqlite3.OperationalError("the database changed while it was copied")
        backup_open_database(twin, dest)


def backup_open_database(src, dest):
    # as_uri() cannot express the \\?\ prefix, and SQLite does not need it.
    plain = src[4:] if src.startswith("\\\\?\\") else src
    source = sqlite3.connect(Path(plain).as_uri() + "?mode=ro", uri=True, timeout=30)
    try:
        target = sqlite3.connect(dest)
        try:
            source.backup(target)
            result = target.execute("PRAGMA quick_check(1)").fetchone()[0]
        finally:
            target.close()
    finally:
        source.close()
    if result != "ok":
        raise sqlite3.DatabaseError("quick_check: %s" % result)


def copy_one(src, dest):
    """Copy one file and return how it was copied, plus a warning or None."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if not is_sqlite(src):
        shutil.copy2(src, dest)
        return "copy", None
    try:
        backup_sqlite(src, dest)
        return "sqlite-backup", None
    except sqlite3.Error as error:
        # Keep the bytes anyway, with the side files that hold recent writes.
        shutil.copy2(src, dest)
        for suffix in SIDECARS:
            if os.path.isfile(src + suffix):
                shutil.copy2(src + suffix, dest + suffix)
        return "copy", "SQLite backup failed (%s); copied the raw files" % error


def remove_logins(dest, rules):
    """Delete saved logins from a database copy. The original is not opened."""
    rules = [r for r in rules if fnmatch.fnmatch(os.path.basename(dest), r["file"])]
    if not rules:
        return 0
    removed = 0
    db = sqlite3.connect(dest)
    try:
        db.execute("PRAGMA secure_delete=ON")  # overwrite the bytes, not just unlink them
        for rule in rules:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                          (rule["table"],)).fetchone():
                removed += db.execute('DELETE FROM "%s" WHERE %s'
                                      % (rule["table"], rule["where"])).rowcount
        db.commit()
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        db.close()
    return removed


def relative_name(path, home):
    """Where a file goes inside the snapshot: its path from home, or from its drive."""
    plain = path[4:] if path.startswith("\\\\?\\") else path
    try:
        return Path(plain).relative_to(os.path.abspath(home))
    except ValueError:
        p = Path(plain)
        return Path("_outside_home", p.drive.replace(":", ""), *p.parts[1:])


def plan(config, folders, only=None):
    """The files to copy, the problems met, and each configured path that matched nothing."""
    items, problems, absent, seen = [], [], [], set()

    def fill(template, change=str):
        for name, folder in folders.items():
            template = template.replace("{%s}" % name, change(str(folder)))
        return template

    skipped = [Path(long_path(fill(p))) for p in config.get("excludePaths", [])]
    for source in config["sources"]:
        if only and source["id"] not in only:
            continue
        for template in source["paths"]:
            files = [f for f in find_files(fill(template, glob.escape), config["exclude"], problems)
                     if not any(Path(f).is_relative_to(s) for s in skipped)]
            if not files:
                absent.append("%s: %s" % (source["id"], template))
            for path in files:
                if path in seen or sidecar_owner(path):
                    continue
                seen.add(path)
                items.append((source["id"], path))
    return items, problems, absent


def take_snapshot(machine, folders, root, config, dry_run=False, now=None, only=None):
    now = now or datetime.datetime.now(datetime.timezone.utc)
    home = folders["home"]
    items, problems, absent = plan(config, folders, only)
    summary = {}
    total = 0
    for source, path in items:
        try:
            size = os.path.getsize(path)
        except OSError:  # gone since it was listed; the copy step reports it
            size = 0
        row = summary.setdefault(source, {"files": 0, "bytes": 0})
        row["files"] += 1
        row["bytes"] += size
        total += size
    manifest = {"machine": machine, "startedAt": now.isoformat(), "sources": summary,
                "absent": absent, "problems": problems, "files": []}
    if dry_run:
        return None, manifest

    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(root).free
    if free < total + SPARE_BYTES:
        raise SystemExit("Not enough space: %d MB to copy, %d MB free. Nothing was copied."
                         % (total >> 20, free >> 20))
    folder = root / ("%s__%s" % (now.strftime("%Y%m%dT%H%M%SZ"), machine))
    folder.mkdir(mode=0o700)
    for source, path in items:
        rel = relative_name(path, home)
        dest = long_path(folder / "files" / rel)
        try:
            before = os.stat(path)
            method, warning = copy_one(path, dest)
            if warning:
                problems.append({"file": str(rel), "problem": warning})
            removed = 0
            if method == "sqlite-backup":
                try:
                    removed = remove_logins(dest, config.get("removeLogins", []))
                except sqlite3.Error as error:
                    problems.append({"file": str(rel), "problem": "logins not removed: %s" % error})
            manifest["files"].append({
                "loginsRemoved": removed,
                "source": source, "path": rel.as_posix(), "method": method,
                "bytes": os.path.getsize(dest), "sha256": sha256_file(dest),
                "modifiedAt": datetime.datetime.fromtimestamp(
                    before.st_mtime, datetime.timezone.utc).isoformat()})
        except OSError as error:
            problems.append({"file": str(rel), "problem": "not copied: %s" % error})
    manifest["finishedAt"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    # Written last: a folder without a manifest is a run that did not finish.
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return folder, manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--machine", required=True, help="short name, e.g. laptop")
    parser.add_argument("--root", help="where snapshots go (default: outside the repo)")
    parser.add_argument("--dry-run", action="store_true", help="count files, copy nothing")
    parser.add_argument("--source", action="append", help="only this source (repeatable)")
    args = parser.parse_args(argv)
    home = Path.home()
    folders = {"home": home, "appdata": appdata_dir(home), "localappdata": local_appdata_dir(home)}
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    unknown = set(args.source or []) - {s["id"] for s in config["sources"]}
    if unknown:
        parser.error("unknown source: %s" % ", ".join(sorted(unknown)))
    folder, manifest = take_snapshot(args.machine, folders, args.root or default_root(home), config, args.dry_run,
                                     only=args.source)
    print("snapshot: %s" % (folder or "dry run, nothing copied"))
    for source, row in manifest["sources"].items():
        print("  %-28s %6d files %9.1f MB" % (source, row["files"], row["bytes"] / 1e6))
    print("  paths that matched nothing: %d" % len(manifest["absent"]))
    for path in manifest["absent"]:
        print("    %s" % path)
    print("  problems: %d" % len(manifest["problems"]))
    for problem in manifest["problems"][:20]:
        print("    %(file)s: %(problem)s" % problem)
    return 1 if manifest["problems"] else 0


if __name__ == "__main__":
    sys.exit(main())
