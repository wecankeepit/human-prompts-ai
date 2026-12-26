import json
import sqlite3

import pytest

from hpai import cursor, store


def make(path, rows, table="cursorDiskKV"):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    for name in ("ItemTable", "cursorDiskKV"):
        db.execute("CREATE TABLE %s (key TEXT UNIQUE, value BLOB)" % name)
    db.executemany("INSERT INTO %s VALUES (?, ?)" % table,
                   [(k, v if v is None else json.dumps(v)) for k, v in rows.items()])
    db.commit()
    db.close()
    return path


def chat(order=(), **more):
    return {"createdAt": 1767225600000, "name": "A title",   # 2026-01-01T00:00:00Z
            "fullConversationHeadersOnly": [{"bubbleId": b} for b in order], **more}


def said(text, at=None, **more):
    return {"type": 1, "text": text, **({"createdAt": at} if at else {}), **more}


def run(tmp_path, rows, lists=None, log=None):
    state = cursor.read_state(make(tmp_path / "state.vscdb", rows))
    lists = lists or cursor.Lists()
    records = cursor.records_of(state, lists, log or {}, "m", "state.vscdb")
    return {r["seenIn"][0]["locator"].split(":")[-1]: r for r in records}, records


def test_only_his_own_words_are_marked_as_his(tmp_path):
    at = "2026-01-02T00:00:0%d.000Z"
    found, _ = run(tmp_path, {
        "composerData:c": chat(), "composerData:s": chat(subagentInfo={"x": 1}), "composerData:n": None,
        "bubbleId:c:his": said("made up"),
        "bubbleId:c:reply": {"type": 2, "text": "no"},
        "bubbleId:c:sim": said("x", isSimulatedMsg=True),
        "bubbleId:c:note": said("<timestamp>now</timestamp>\n<system_notification>\nThe task"),
        "bubbleId:c:button": said(cursor.BUTTONS[0] + "\n\nTo-do's"),
        "bubbleId:c:image": said("", context={"selectedImages": [{"path": "/a/b.png"}]}),
        "bubbleId:s:sub": said("explore"), })
    assert {k: r["author"]["kind"] for k, r in found.items()} == {
        "his": "me", "sim": "notification", "note": "notification", "button": "notification",
        "image": "unknown", "sub": "subagent"}
    assert found["image"]["attachments"][0]["name"] == "b.png"


def test_a_bulk_time_is_replaced_by_the_reply_or_a_span(tmp_path):
    bulk = "2026-02-01T00:00:00.%d00Z"
    order = ["p1", "r1", "p2", "r2", "p3", "r3"]
    rows = {"composerData:c": chat(order), "bubbleId:c:off": said("d", "2026-01-05T00:00:00Z")}
    for n, text in enumerate("abc", 1):
        rows["bubbleId:c:p%d" % n] = said(text, bulk % n)
        rows["bubbleId:c:r%d" % n] = {"type": 2}
    rows["bubbleId:c:r1"]["timingInfo"] = {"clientStartTime": 5.5, "clientRpcSendTime": 1767312000000}
    rows["bubbleId:c:r3"]["timingInfo"] = {"clientRpcSendTime": 1767398400000}
    found, _ = run(tmp_path, rows)
    assert found["p1"]["timestamp"] == {"utc": "2026-01-02T00:00:00.000Z", "precision": "second",
                                        "basis": "start of the reply"}
    assert found["p2"]["timestamp"] == {
        "utc": None, "precision": "range", "earliestUtc": "2026-01-02T00:00:00.000Z",
        "latestUtc": "2026-01-03T00:00:00.000Z"}
    assert found["off"]["timestamp"]["basis"] == "prompt"
    assert found["off"]["conversation"]["onThread"] is False


def test_a_sent_message_dates_a_prompt_only_when_one_time_fits(tmp_path):
    def sent(day, text):
        return {"role": "user", "content": [{"type": "text", "text":
                "<timestamp>Friday, Jan %d, 2026, 3:22 PM (UTC-4)</timestamp>\n"
                "<user_query>\n%s\n</user_query>" % (day, text)}]}
    rows = {"composerData:c": chat(["a", "b", "z"]),
            "agentKv:blob:1": sent(2, "once"), "agentKv:blob:2": sent(3, "twice"),
            "agentKv:blob:3": sent(4, "twice")}
    for n, (key, text) in enumerate((("a", "once"), ("b", "twice"), ("z", "never"))):
        rows["bubbleId:c:" + key] = said(text, "2026-02-01T00:00:00.%d00Z" % n)
    found, _ = run(tmp_path, rows)
    assert found["a"]["timestamp"]["utc"] == "2026-01-02T19:22:00.000Z"
    assert found["a"]["timestamp"]["precision"] == "minute"
    assert found["b"]["timestamp"]["precision"] == "range"


def test_neighbours_settle_a_repeated_text(tmp_path):
    lists = cursor.Lists()
    day = lambda n: cursor.from_iso("2026-01-%02dT00:00:00Z" % n)
    lists.by_words.update({"go": {day(2), day(4)}, "mid": {day(3)}})
    lists.projects["c"] = "my app"
    rows = {"composerData:c": chat("123")}
    for n, text in enumerate(("go", "mid", "go"), 1):
        rows["bubbleId:c:%d" % n] = said(text, "2026-02-01T00:00:00Z")
    found, _ = run(tmp_path, rows, lists)
    assert [found[k]["timestamp"]["utc"][8:10] for k in "123"] == ["02", "03", "04"]
    assert found["1"]["conversation"]["project"] == "my app"


def test_a_repeated_text_does_not_take_another_prompts_time(tmp_path):
    lists = cursor.Lists()
    day = lambda n: cursor.from_iso("2026-01-%02dT00:00:00Z" % n)
    lists.by_words.update({"go": {day(2)}, "mid": {day(3)}, "both": {day(4)}})
    rows = {"composerData:c": chat("1234"), "composerData:d": chat("5")}
    for n, text in enumerate(("go", "mid", "go", "both"), 1):
        rows["bubbleId:c:%d" % n] = said(text, "2026-02-01T00:00:00Z")
    rows["bubbleId:d:5"] = said("both", "2026-02-01T00:00:00Z")
    found, records = run(tmp_path, rows, lists)
    assert len(records) == 5
    assert found["1"]["timestamp"]["utc"][8:10] == "02"
    assert found["3"]["timestamp"]["earliestUtc"][8:10] == "03"
    assert found["4"]["timestamp"]["precision"] == "range"   # the other chat may have sent it


def test_the_project_comes_from_the_files_when_only_one_fits(tmp_path):
    files = lambda *names: {"originalFileStates": {"file:///Users/me/develop/%s/a.py" % n: {} for n in names}}
    found, _ = run(tmp_path, {
        "composerData:c": chat(**files("my%20app")), "composerData:d": chat(**files("one", "two")),
        "bubbleId:c:1": said("a", "2026-01-02T00:00:00Z"), "bubbleId:d:2": said("b", "2026-01-02T00:00:00Z"),
        "bubbleId:d:3": said("c", "2026-01-02T00:00:00Z",
                             workspaceProjectDir="/Users/me/.cursor/projects/Users-me-develop-big-app")})
    assert [found[k]["conversation"]["project"] for k in "123"] == ["my app", None, "big-app"]


def test_one_prompt_under_two_ids_is_kept_once(tmp_path):
    _, records = run(tmp_path, {
        "composerData:c": chat(), "bubbleId:c:1": said("go", "2026-01-02T00:00:00Z"),
        "bubbleId:c:2": said("go", "2026-01-02T00:00:01Z"),
        "bubbleId:c:3": said("go", "2026-01-02T00:09:00Z")})
    assert sorted(len(r["seenIn"]) for r in records) == [1, 2]


def test_lists_add_only_prompts_that_no_bubble_has(tmp_path):
    made = lambda ms, text, kind="composer": {
        "unixMs": ms, "generationUUID": "g%d" % ms, "type": kind, "textDescription": text}
    make(tmp_path / "ws" / "w1" / "state.vscdb", {
        "aiService.prompts": [{"text": t, "commandType": 4} for t in
                              ("early", "in a  bubble", "between", "listed", "")],
        "aiService.generations": [made(1767484800000, "listed"), made(1767484800001, "a.py", "apply"),
                                  made(1767571200000, "only sent")],
        "composer.composerData": {"allComposers": [
            {"composerId": "c", "createdAt": 1767225600000}]}}, "ItemTable")
    (tmp_path / "ws" / "w1" / "workspace.json").write_text('{"folder": "file:///c%3A/x/my%20app"}')
    lists = cursor.read_lists(tmp_path / "ws")
    _, records = run(tmp_path, {"composerData:c": chat(),
                                "bubbleId:c:1": said("in a bubble", "2026-01-02T00:00:00Z")}, lists)
    new = {r["prompt"]["text"]: r for r in cursor.list_records(lists, records, "m")}
    assert records[0]["conversation"]["project"] == "my app"
    assert set(new) == {"early", "between", "listed", "only sent"}
    assert new["early"]["timestamp"]["earliestUtc"] == "2026-01-01T00:00:00.000Z"
    assert new["early"]["timestamp"]["latestUtc"] == "2026-01-02T00:00:00.000Z"
    assert new["between"]["timestamp"]["latestUtc"] == "2026-01-04T00:00:00.000Z"
    assert new["listed"]["timestamp"]["precision"] == "ms"
    assert new["listed"]["conversation"]["project"] == "my app"


def test_the_older_export_restores_a_rewritten_time(tmp_path):
    log = tmp_path / "log.jsonl"
    log.write_text(json.dumps({"timestamp": "2026-01-02T00:00:00Z", "conversation_id": "c",
                               "prompt": "a"}) + "\n")
    rows = {"composerData:c": chat(["1", "2", "3"])}
    for n, text in enumerate("abc", 1):
        rows["bubbleId:c:%d" % n] = said(text, "2026-02-01T00:00:00Z")
    found, _ = run(tmp_path, rows, log=cursor.read_log(log))
    assert found["1"]["timestamp"]["basis"] == "older export"
    assert found["2"]["timestamp"]["earliestUtc"] == "2026-01-02T00:00:00.000Z"


def test_a_database_in_use_is_refused(tmp_path):
    path = make(tmp_path / "state.vscdb", {})
    (tmp_path / "state.vscdb-wal").write_bytes(b"waiting")
    with pytest.raises(SystemExit):
        cursor.read_state(path)


def test_whole_run_reports_counts_and_repeats_safely(tmp_path, capsys):
    path = make(tmp_path / "state.vscdb", {
        "composerData:c": chat(), "bubbleId:c:1": said("private words", "2026-01-02T00:00:00Z"),
        "bubbleId:c:2": said("undated")})
    args = ["--machine", "m", "--state", str(path), "--db", str(tmp_path / "p.db"),
            "--sample", str(tmp_path / "s.md")]
    cursor.main(args)
    out = capsys.readouterr().out
    assert "private words" not in out and json.loads(out)["saved"]["new"] == 2
    cursor.main(args)
    assert json.loads(capsys.readouterr().out)["saved"]["unchanged"] == 2
