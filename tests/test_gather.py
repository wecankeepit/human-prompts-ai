import json

import pytest

from hpai import gather, page, snapshot, store
from hpai.common import split_background


@pytest.fixture(autouse=True)
def own_settings_folder(monkeypatch):
    for name in ("XDG_CONFIG_HOME", "APPDATA", "LOCALAPPDATA"):
        monkeypatch.delenv(name, raising=False)


def transcript(home, *texts):
    path = home / ".claude" / "projects" / "p" / "s.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps({
        "type": "user", "uuid": str(n), "timestamp": "2026-08-01T00:00:0%d.000Z" % n, "sessionId": "s",
        "message": {"role": "user", "content": text}}) + "\n" for n, text in enumerate(texts)), encoding="utf-8")


def shown(folder):
    text = (folder / "page" / "prompts.js").read_text(encoding="utf-8")
    return json.loads(text.removeprefix("window.PROMPTS = ").removesuffix(";\n"))


def test_a_run_makes_the_database_and_the_page_and_quotes_nothing(tmp_path, capsys):
    transcript(tmp_path / "home", "fix the </script> tag", "<task-notification>done")
    args = ["--machine", "m", "--home", str(tmp_path / "home"), "--folder", str(tmp_path / "out")]
    assert gather.main(args) == 0 and "fix the" not in capsys.readouterr().out
    first = shown(tmp_path / "out")
    assert [(e["text"], e["who"]) for e in first] == [("fix the </script> tag", "me"), ("<task-notification>done", "notification")]
    assert gather.main(args) == 0 and shown(tmp_path / "out") == first


def test_a_deleted_prompt_stays(tmp_path):
    args = ["--machine", "m", "--home", str(tmp_path / "home"), "--folder", str(tmp_path / "out")]
    transcript(tmp_path / "home", "one", "two")
    gather.main(args)
    transcript(tmp_path / "home", "one")
    gather.main(args)
    assert [e["text"] for e in shown(tmp_path / "out")] == ["one", "two"]


def test_one_broken_tool_does_not_stop_the_others(tmp_path):
    def broken(*_):
        raise KeyError("a secret prompt")
    transcript(tmp_path, "mine")
    db = store.open_store(tmp_path / "x.db")
    report = gather.gather(db, tmp_path, "m", {"codex": broken, "claude-code": gather.read_claude_code})
    assert report["failed"] == {"codex": "KeyError"} and report["read"]["claude-code"]["typed by a person"] == 1


def test_a_snapshot_reads_like_a_home_folder(tmp_path):
    transcript(tmp_path / "home", "kept")
    home = tmp_path / "home"
    folders = {"home": home, "appdata": snapshot.appdata_dir(home), "localappdata": snapshot.local_appdata_dir(home)}
    copy, _ = snapshot.take_snapshot("m", folders, tmp_path / "copies", json.loads(snapshot.CONFIG.read_text(encoding="utf-8")))
    db = store.open_store(tmp_path / "x.db")
    gather.gather(db, copy / "files", "m")
    assert page.write(db, tmp_path / "page").is_file()
    assert db.execute("SELECT count(*) FROM prompts").fetchone() == (1,)


def test_prompts_are_never_written_inside_the_repository():
    with pytest.raises(SystemExit):
        store.open_store(gather.Path(gather.__file__).parents[1] / "prompts.db")


@pytest.mark.parametrize("text, expected", [
    ("BACKGROUND\nold\nFOREGROUND\nnew", ("new", "old")), ("BACKGROUND:\nold\nQUESTION\nnew", ("new", "old")),
    ("no headings", ("no headings", None)), ("BACKGROUND\nonly this", ("BACKGROUND\nonly this", None))])
def test_only_typed_headings_split_a_prompt(text, expected):
    assert split_background(text) == expected
