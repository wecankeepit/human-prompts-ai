import json
import os
import sqlite3

import pytest

from hpai import snapshot

CONFIG = json.loads(snapshot.CONFIG.read_text(encoding="utf-8"))


def write(path, text="made up"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


@pytest.fixture
def home(tmp_path):
    return tmp_path / "home"


def run(home, tmp_path, **kw):
    folders = {"home": home, "appdata": home / "appdata", "localappdata": home / "local"}
    return snapshot.take_snapshot("test-box", folders, tmp_path / "out", CONFIG, **kw)


def test_copies_files_and_leaves_the_source_alone(home, tmp_path):
    src = write(home / ".claude/projects/p/a.jsonl", '{"made":"up"}\n')
    before = (src.read_bytes(), os.stat(src).st_mtime_ns)
    folder, manifest = run(home, tmp_path)
    assert (folder / "files/.claude/projects/p/a.jsonl").read_bytes() == before[0]
    assert (src.read_bytes(), os.stat(src).st_mtime_ns) == before
    assert manifest["machine"] == "test-box"
    assert manifest["problems"] == []
    assert "claude-code: {home}/.claude/history.jsonl" in manifest["absent"]
    assert "claude-code: {home}/.claude/projects" not in manifest["absent"]
    assert json.loads((folder / "manifest.json").read_text())["files"][0]["source"] == "claude-code"


def test_open_database_keeps_rows_still_in_the_wal(home, tmp_path):
    path = home / ".hermes/state.db"
    path.parent.mkdir(parents=True)
    live = sqlite3.connect(path)
    live.execute("PRAGMA journal_mode=WAL")
    live.execute("CREATE TABLE t (x)")
    live.execute("INSERT INTO t VALUES ('recent')")
    live.commit()
    folder, manifest = run(home, tmp_path)
    copy = sqlite3.connect(folder / "files/.hermes/state.db")
    assert copy.execute("SELECT x FROM t").fetchall() == [("recent",)]
    assert [f["method"] for f in manifest["files"]] == ["sqlite-backup"]
    live.close()


def test_damaged_database_is_still_copied_and_reported(home, tmp_path):
    bad = home / ".hermes/state.db"
    bad.parent.mkdir(parents=True)
    bad.write_bytes(snapshot.SQLITE_MAGIC + b"junk" * 500)
    folder, manifest = run(home, tmp_path)
    assert (folder / "files/.hermes/state.db").read_bytes() == bad.read_bytes()
    assert len(manifest["problems"]) == 1


def test_credentials_and_automated_stores_are_left_out(home, tmp_path):
    write(home / "appdata/Claude/local-agent-mode-sessions/x/.claude/.credentials.json")
    write(home / "appdata/Claude/local-agent-mode-sessions/x/.claude/projects/s.jsonl")
    write(home / ".gemini/another-tool/conversations/a.pb")
    write(home / ".hermes-tests/sessions/c.json")
    write(home / ".gemini/antigravity-cli/conversations/b.pb")
    _, manifest = run(home, tmp_path)
    assert sorted(f["path"].rsplit("/", 1)[1] for f in manifest["files"]) == ["b.pb", "s.jsonl"]


def test_dry_run_writes_nothing(home, tmp_path):
    write(home / ".codex/session_index.jsonl")
    folder, manifest = run(home, tmp_path, dry_run=True)
    assert folder is None and not (tmp_path / "out").exists()
    assert manifest["sources"]["codex"]["files"] == 1


def test_stops_before_copying_when_the_disk_is_too_full(home, tmp_path, monkeypatch):
    write(home / ".codex/session_index.jsonl")
    monkeypatch.setattr(snapshot, "SPARE_BYTES", 1 << 60)
    with pytest.raises(SystemExit, match="Not enough space"):
        run(home, tmp_path)
    assert list((tmp_path / "out").iterdir()) == []


def test_can_copy_a_single_source(home, tmp_path):
    write(home / ".codex/session_index.jsonl")
    write(home / ".claude/history.jsonl")
    _, manifest = run(home, tmp_path, only=["codex"])
    assert list(manifest["sources"]) == ["codex"]


@pytest.mark.parametrize("leftover_wal", [False, True])
def test_adds_no_files_beside_a_closed_wal_database(home, tmp_path, leftover_wal):
    path = home / ".hermes/state.db"
    path.parent.mkdir(parents=True)
    live = sqlite3.connect(path)
    live.execute("PRAGMA journal_mode=WAL")
    live.execute("CREATE TABLE t (x)")
    live.execute("INSERT INTO t VALUES ('kept')")
    live.commit()
    if leftover_wal:  # as after a crash: recent rows only in the -wal, no -shm
        saved = {s: (path.parent / ("state.db" + s)).read_bytes() for s in ("", "-wal")}
    live.close()
    if leftover_wal:
        for suffix, data in saved.items():
            (path.parent / ("state.db" + suffix)).write_bytes(data)
    before = sorted(p.name for p in path.parent.iterdir())
    folder, manifest = run(home, tmp_path)
    assert sorted(p.name for p in path.parent.iterdir()) == before
    assert manifest["problems"] == []
    copies = folder / "files/.hermes"
    assert [p.name for p in copies.iterdir()] == ["state.db"]
    copy = sqlite3.connect(copies / "state.db")
    assert copy.execute("SELECT x FROM t").fetchall() == [("kept",)]


def test_finds_the_windows_claude_data_folder_and_cursor_backups(home, tmp_path):
    write(home / "local/Claude-Data/claude_x/claude-code-sessions/a.json")
    write(home / "appdata/Cursor/User/globalStorage/state.vscdb.backup")
    _, manifest = run(home, tmp_path)
    assert {f["path"].rsplit("/", 1)[1] for f in manifest["files"]} == {"a.json", "state.vscdb.backup"}


def test_saved_logins_are_removed_from_the_copy_only(home, tmp_path):
    path = home / ".local/share/opencode/opencode.db"
    path.parent.mkdir(parents=True)
    db = sqlite3.connect(path)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE credential (value)")
    db.execute("INSERT INTO credential VALUES ('made-up-login')")
    db.execute("CREATE TABLE message (text)")
    db.execute("INSERT INTO message VALUES ('made up')")
    db.commit()
    folder, manifest = run(home, tmp_path)
    copy = folder / "files/.local/share/opencode/opencode.db"
    assert b"made-up-login" not in copy.read_bytes()
    assert [p.name for p in copy.parent.iterdir()] == ["opencode.db"]
    assert manifest["files"][0]["loginsRemoved"] == 1
    assert sqlite3.connect(copy).execute("SELECT text FROM message").fetchall() == [("made up",)]
    assert db.execute("SELECT count(*) FROM credential").fetchone() == (1,)
    db.close()


def test_a_file_that_vanishes_is_reported_and_the_rest_is_copied(home, tmp_path, monkeypatch):
    gone = write(home / ".claude/projects/p/a.jsonl")
    write(home / ".claude/projects/p/b.jsonl")
    listed = snapshot.plan

    def plan_then_delete(*args):
        result = listed(*args)
        gone.unlink()
        return result

    monkeypatch.setattr(snapshot, "plan", plan_then_delete)
    _, manifest = run(home, tmp_path)
    assert [f["path"] for f in manifest["files"]] == [".claude/projects/p/b.jsonl"]
    assert len(manifest["problems"]) == 1
