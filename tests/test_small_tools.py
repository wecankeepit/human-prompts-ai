import collections
import hashlib
import json
import re
import sqlite3

from hpai import small_tools
from hpai.small_tools import collect

T = "2026-08-01T00:00:%02d.000Z"


def gather(home, tool):
    problems = collections.Counter()
    records, _ = collect([home], "m", [tool], problems)
    return records, problems


def his(records):
    return [r["prompt"]["text"] for r in records if r["author"]["kind"] == "me"]


def put(path, *rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


def database(path, *statements):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    for statement, *rows in statements:
        db.execute(statement) if not rows else db.executemany(statement, rows)
    db.commit()
    db.close()


# Codex

def meta(**more):
    return {"type": "session_meta", "payload": {"id": "s1", "cwd": "/Users/x/develop/proj", "source": "vscode", **more}}


def turn(name, trigger=None):
    return {"type": "event_msg", "payload": {"type": "task_started", "turn_id": name,
                                             "turn_attribution": {"turn_trigger": trigger}}}


def item(own, text, at=0, turn="t1", images=()):
    return {"type": "event_msg", "timestamp": T % at, "payload": {"type": "item_completed", "turn_id": turn, "item": {
        "type": "UserMessage", "id": own, "content": [{"type": "text", "text": text}] + [
            {"type": "local_image", "path": p} for p in images]}}}


def response(text, at=0):
    return {"type": "response_item", "timestamp": T % at, "payload": {
        "type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}}


def test_codex_counts_each_prompt_once_and_leaves_out_other_threads(tmp_path):
    put(tmp_path / ".codex/session_index.jsonl", {"id": "s1", "thread_name": "old"}, {"id": "s1", "thread_name": "new"})
    put(tmp_path / ".codex/sessions/2026/a.jsonl", meta(), turn("t1", "composer"),
        {"type": "turn_context", "payload": {"turn_id": "t1", "model": "gpt-x"}},
        response("<environment_context>x"), response("fix it"), item("i1", "fix it", images=["/tmp/a/pic.png"]),
        turn("t2", "app_tool_send_message"), item("i2", "from a thread", 5, "t2"))
    records, _ = gather(tmp_path, "codex")
    assert his(records) == ["fix it"]
    assert records[0]["model"]["name"] == "gpt-x"
    assert records[0]["conversation"]["title"] == "new"
    assert records[0]["conversation"]["project"] == "proj"
    assert records[0]["attachments"][0]["name"] == "pic.png"
    assert records[1]["author"]["kind"] == "other-session"


def test_codex_splits_files_and_pastes_from_his_words(tmp_path):
    folder = "0" * 8 + "-0000-0000-0000-" + "0" * 12
    paste = tmp_path / ".codex/attachments" / folder / "Pasted text.txt"
    paste.parent.mkdir(parents=True)
    paste.write_text("the log")
    put(tmp_path / ".codex/sessions/a.jsonl", meta(), item(
        "i1", "# Files mentioned by the user:\n\n## a.pdf: /Users/x/a.pdf\n\n## Pasted text.txt: %s\n\n"
              "## My request for Codex:\nread both\n## My request:\nis my own heading" % paste))
    record = gather(tmp_path, "codex")[0][0]
    assert record["prompt"]["text"] == "read both\n## My request:\nis my own heading"
    assert record["background"] == [{"text": "the log", "basis": "marked"}]
    assert [a["name"] for a in record["attachments"]] == ["a.pdf"]


def test_codex_older_files_programs_and_subagents(tmp_path):
    put(tmp_path / ".codex/sessions/a.jsonl", meta(), response("<environment_context>x"), response("older", 3))
    put(tmp_path / ".codex/sessions/b.jsonl", meta(id="s2", source="exec"), item("i1", "run"))
    put(tmp_path / ".codex/sessions/c.jsonl", meta(id="s3", source={"subagent": "x"}), item("i1", "look"))
    records, _ = gather(tmp_path, "codex")
    assert his(records) == ["older"]
    assert [r["author"]["kind"] for r in records] == ["notification", "me", "script", "subagent"]


def test_codex_resent_prompts_and_editor_escapes(tmp_path):
    ids = ["%s%s" % (c * 8, "-0000-0000-0000-000000000000") for c in "abc"]
    folder = tmp_path / ".codex/sessions"
    put(folder / ("1-%s.jsonl" % ids[0]), meta(id=ids[0]), {**item("i1", "stays"), "ordinal": 3},
        {**item("i2", "was \\> wrong\\\nx&#x20;", images=["/t/a.png"]), "ordinal": 9})
    put(folder / ("2-%s_%s.jsonl" % (ids[0], ids[1])), meta(
        id=ids[0], history_base={"thread_id": ids[0], "end_ordinal_exclusive": 9}), {**item("i3", "right"), "ordinal": 9})
    records, _ = gather(tmp_path, "codex")
    assert his(records) == ["stays", "was > wrong\nx", "right"]
    assert [r["conversation"]["onThread"] for r in records] == [True, False, True]
    assert {r["conversation"]["id"] for r in records} == {ids[0]}


def test_codex_lists_an_image_once_and_leaves_out_handoffs(tmp_path):
    put(tmp_path / ".codex/sessions/a.jsonl", meta(), item(
        "i1", "\n# Files mentioned by the user:\n\n## a.png: /t/a.png\n\n## My request:\nlook", images=["/t/a.png"]),
        item("i2", "\n## Referenced ChatGPT conversation:\nx\n## My request:\nContinuing from"))
    records, _ = gather(tmp_path, "codex")
    assert his(records) == ["look"] and len(records[0]["attachments"]) == 1


def test_codex_question_form_keeps_only_typed_answers(tmp_path):
    form = lambda *answers: "<send_user_message_question_reply>\n%s\n</send_user_message_question_reply>" % json.dumps(
        [{"questionItemId": "x", "question": "Which?", "answer": a} for a in answers])
    call = {"type": "response_item", "payload": {"type": "function_call", "name": "request_user_input_async",
                                                 "arguments": json.dumps({"questions": [{"options": ["Red", "Blue"]}]})}}
    put(tmp_path / ".codex/sessions/a.jsonl", meta(), call, item("i1", form("Red", "blue, but darker")), item("i2", form("Blue")))
    records, _ = gather(tmp_path, "codex")
    assert his(records) == ["blue, but darker"] and records[0]["background"] == [{"text": "Which?", "basis": "question"}]
    assert records[1]["author"]["kind"] == "notification"


# opencode

def test_opencode_skips_subagents_and_synthetic_parts(tmp_path):
    part = lambda n, message, **data: (n, message, 1, json.dumps(data))
    said = json.dumps({"role": "user", "time": {"created": 1790000000000}, "model": {"modelID": "m1"}})
    database(tmp_path / ".local/share/opencode/opencode.db",
             ("CREATE TABLE session (id, parent_id, title, directory, version)",),
             ("CREATE TABLE message (id, session_id, time_created, data)",),
             ("CREATE TABLE part (id, message_id, time_created, data)",),
             ("INSERT INTO session VALUES (?,?,?,?,?)", ("s", None, "T", "/d/proj", "1"), ("c", "s", "sub", "/d/proj", "1")),
             ("INSERT INTO message VALUES (?,?,?,?)", ("m1", "s", 1, said), ("m2", "c", 2, said), ("m3", "s", 3, said),
              ("m4", "s", 4, '{"role": "assistant"}')),
             ("INSERT INTO part VALUES (?,?,?,?)", part(1, "m1", type="text", text="hello"),
              part(2, "m1", type="text", text="Called the Read tool", synthetic=True),
              part(3, "m1", type="file", filename="a.png", mime="image/png", url="data:image/png;base64,aGk="),
              part(4, "m2", type="text", text="explore"), part(5, "m3", type="text", text="Continue", synthetic=True)))
    records, _ = gather(tmp_path, "opencode")
    assert his(records) == ["hello"]
    assert records[0]["attachments"][0]["bytes"] == 2
    assert [r["author"]["kind"] for r in records] == ["me", "subagent", "notification"]


def test_opencode_newer_tables(tmp_path):
    said = lambda text, **more: json.dumps({"text": text, "time": {"created": 1790000000000}, **more})
    database(tmp_path / ".local/share/opencode/opencode.db",
             ("CREATE TABLE session_v2 (id, parent_id, title, directory, version, model)",),
             ("CREATE TABLE session_message (id, session_id, type, time_created, data)",),
             ("INSERT INTO session_v2 VALUES (?,?,?,?,?,?)", ("s", None, "T", "/d/p", "2", '{"id": "m"}')),
             ("INSERT INTO session_message VALUES (?,?,?,?,?)",
              ("a", "s", "user", 1, said("hi", metadata={"displayText": "hi"})), ("b", "s", "synthetic", 2, said("x")),
              ("c", "s", "user", 3, said("transcribe"))))
    records, _ = gather(tmp_path, "opencode")
    assert his(records) == ["hi"] and records[0]["model"]["name"] == "m"
    assert records[1]["author"]["kind"] == "script" and len(records) == 2


# Antigravity

def number(value):
    out = b""
    while value > 127:
        out, value = out + bytes([value & 127 | 128]), value >> 7
    return out + bytes([value])


def pb(field, value):
    if isinstance(value, int):
        return number(field << 3) + number(value)
    value = value.encode() if isinstance(value, str) else value
    return number(field << 3 | 2) + number(len(value)) + value


def test_antigravity_reads_steps_and_transcript(tmp_path):
    root, start = tmp_path / ".gemini/antigravity", 1785542400   # 2026-08-01T00:00:00Z
    at = lambda s: pb(5, pb(1, pb(1, start + s)))
    database(root / "conversations/chat.db",
             ("CREATE TABLE steps (idx, step_type, step_payload)",), ("CREATE TABLE gen_metadata (data)",),
             ("CREATE TABLE parent_references (data)",), ("INSERT INTO parent_references VALUES (?)", (pb(6, "chat"),)),
             ("INSERT INTO gen_metadata VALUES (?)", (pb(1, pb(21, "Model (High)")),)),
             ("INSERT INTO steps VALUES (?,?,?)", (0, 14, at(0) + pb(19, pb(2, "whole"))),
              (1, 15, b"reply"), (2, 14, at(2) + pb(19, pb(3, pb(1, "part ")) + pb(3, pb(1, "two")))),
              (4, 14, at(4) + pb(19, pb(3, pb(1, "see ")) + pb(3, pb(2, "file")))),
              (6, 14, at(6) + pb(19, pb(9, pb(1, "image/png") + pb(4, "a.png"))))))
    row = lambda step, s, text: {"step_index": step, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at":
                                 "2026-08-01T00:00:%02dZ" % s, "content": "<USER_REQUEST>\n%s\n</USER_REQUEST>\n<X>" % text}
    put(root / "brain/chat/.system_generated/logs/transcript_full.jsonl", row(0, 0, "whole"),
        {"step_index": 1, "type": "PLANNER_RESPONSE", "source": "MODEL", "model": "gem"},
        row(4, 4, "see @a.py"), row(4, 30, "first wording"))
    records, _ = gather(tmp_path, "antigravity")
    assert his(records) == ["whole", "part two", "see @a.py", "first wording"]
    assert [r["conversation"]["onThread"] for r in records] == [True] * 4 + [False]
    assert records[0]["model"] == {"name": "gem", "basis": "reply"}
    assert records[1]["model"] == {"name": "Model (High)", "basis": "chat"}
    assert records[0]["timestamp"]["utc"] == "2026-08-01T00:00:00.000Z"
    assert records[3]["author"]["kind"] == "unknown" and records[3]["attachments"][0]["name"] == "a.png"


def test_antigravity_reads_encrypted_chats_from_the_search_index(tmp_path):
    root = tmp_path / ".gemini/antigravity"
    (root / "conversations").mkdir(parents=True)
    (root / "conversations/old.pb").write_bytes(b"secret")
    database(root / "conversation_summaries.db",
             ("CREATE TABLE conversation_summaries (conversation_id, title, last_user_input_time, raw_summary, workspace_uris)",),
             ("CREATE TABLE conversations_fts (conversation_id, chunk_index, user_body, user_step_byte_offsets)",),
             ("INSERT INTO conversation_summaries VALUES (?,?,?,?,?)",
              ("old", "T", "2026-03-02T00:00:00Z", pb(7, pb(1, 1772323200)), '["file:///d/c%20v"]')),   # 2026-03-01
             ("INSERT INTO conversations_fts VALUES (?,?,?,?)", ("old", -1, "T", "[]"),
              ("old", 0, "h\u00e9llo\nnext", "[[0, 0], [5, 7]]"), ("old", 1, "last", "[[9, 0]]")))
    records, problems = gather(tmp_path, "antigravity")
    assert his(records) == ["h\u00e9llo", "next", "last"]
    assert records[0]["timestamp"]["earliestUtc"][:10] == "2026-03-01"
    assert records[0]["timestamp"]["utc"] is None and records[0]["conversation"]["project"] == "c v"
    assert records[2]["timestamp"]["utc"] == "2026-03-02T00:00:00.000Z"


# Hermes

def test_hermes_drops_notices_repeats_and_wrappers(tmp_path):
    rows = [("s", "do it", 100, 1, 0, None, "u1"), ("s", "do it", 101, 0, 1, None, "u2"), ("s", "do it", 900, 1, 0, None, "u3"),
            ("s", "undone", 200, 0, 0, None, "u4"), ("s", "[IMPORTANT: Background process x", 300, 1, 0, None, "u5"),
            ("s", "notice", 400, 1, 0, "process_complete", "u6"), ("c", "task", 500, 1, 0, None, "u7"),
            ("o", "test", 500, 1, 0, None, "u8"),
            ("s", "[The user sent an image~ Here's what I can see:\na [b] c]\n[If you need a closer look, use "
                  "vision_analyze with image_url: /x.png ~]\n\nwhat is this?\n\n[Image attached at: /t/x.png]\n\n"
                  "--- Attached Context ---\n\nstuff", 600, 1, 0, None, "u9")]
    database(tmp_path / ".hermes/state.db",
             ("CREATE TABLE sessions (id, source, parent_session_id, cwd, model, title)",),
             ("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id, content, timestamp, active, compacted, "
              "display_kind, message_uid, role DEFAULT 'user')",),
             ("INSERT INTO sessions VALUES (?,?,?,?,?,?)", ("s", "desktop", None, "/d/p", "m", "T"),
              ("c", "desktop", "s", "/d/p", "m", "T"), ("o", "oneshot", None, "/d/p", "m", "T")),
             ("INSERT INTO messages (session_id, content, timestamp, active, compacted, display_kind, message_uid) "
              "VALUES (?,?,?,?,?,?,?)", *rows))
    records, problems = gather(tmp_path, "hermes")
    assert his(records) == ["do it", "do it", "undone", "what is this?"]
    assert problems["hermes: repeated rows"] == 1
    assert [r["conversation"]["onThread"] for r in records][:3] == [True, True, False]
    assert records[-1]["attachments"][0]["name"] == "x.png"


def test_hermes_drops_added_notes_captions_and_rewritten_rows(tmp_path):
    ask, caption = "what is this?", "What do you see in this image?"
    rows = [("s", "first\n\nmore", 100, "u1"), ("s", "second\n@image:/x/a.png\n[screenshot]", 200, "u2"),
            ("s", "third", 300, "u3"), ("s", "third", 400, "u4"), ("s", "third", 400, "u4b"),
            # Compaction: prompts with the time it ran, and two joined in one.
            ("s", "second\n@image:`/x y/a.png`\n[Attached image — stripped after compression]", 500.0, "u5"),
            ("s", "third", 500.00001, "u6"), ("s", "first\n\nmore\n\nthird", 100, "u7"),
            ("s", "[The user attached an image: a.png]\n[Examine it with the vision_analyze tool using image_url: /a.png]"
                  "\n\n" + ask, 600, "u8"),
            ("s", "@image:/a.png\n[screenshot]\n\n" + caption, 700, "u9"), ("s", caption, 800, "u10"),
            ("s", "go\n\n[Your active task list was preserved across context compression]\n- [>] x", 900, "u11"),
            ("s", "why?\n[screenshot]\n[System: The skills available in this conversation changed after x.\n - y]", 950, "u12"),
            ("c", "test", 100, "u13")]
    database(tmp_path / ".hermes/state.db",
             ("CREATE TABLE sessions (id, source, cwd)",),
             ("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id, content, timestamp, message_uid, role DEFAULT 'user')",),
             ("INSERT INTO sessions VALUES (?,?,?)", ("s", "desktop", "/d/p"), ("c", "cli", "/d/p")),
             ("INSERT INTO messages (session_id, content, timestamp, message_uid) VALUES (?,?,?,?)", *rows))
    records, problems = gather(tmp_path, "hermes")
    assert his(records) == ["first\n\nmore", "second", "third", "third", ask, caption, "go", "why?"]
    assert problems["hermes: repeated rows"] == 4
    assert [r["author"]["kind"] for r in records if r["author"]["kind"] != "me"] == ["unknown", "script"]


# Gemini CLI

def test_gemini_cli_joins_the_log_with_the_chat(tmp_path, monkeypatch):
    monkeypatch.setattr(small_tools, "PROGRAM_FOLDER", re.compile("nothing"))   # tests run under /tmp
    (tmp_path / "Desktop/site").mkdir(parents=True)
    folder = tmp_path / ".gemini/tmp" / hashlib.sha256(str(tmp_path / "Desktop/site").encode()).hexdigest()
    put(folder / "logs.json", [
        {"sessionId": "s", "messageId": 0, "type": "user", "message": "/help", "timestamp": T % 0},
        {"sessionId": "s", "messageId": 1, "type": "user", "message": "hi", "timestamp": T % 10}])
    put(folder / "chats/session.json", {"sessionId": "s", "messages": [
        {"type": "user", "content": "hi", "timestamp": T % 11}, {"type": "gemini", "model": "g", "content": "yo"},
        {"type": "user", "content": [{"text": "only here"}], "timestamp": T % 30},
        {"type": "user", "content": "[Function Response: read_many_files]", "timestamp": T % 40}]})
    records, _ = gather(tmp_path, "gemini-cli")
    assert his(records) == ["/help", "hi", "only here"]
    assert [r["model"]["name"] for r in records] == [None, "g", None, None]
    assert {r["conversation"]["project"] for r in records} == {"site"}


# Cowork

def test_cowork_reads_hidden_transcripts(tmp_path, monkeypatch):
    monkeypatch.setattr(small_tools, "appdata_dir", lambda home: home / "app")
    said = lambda own, text, **more: {"type": "user", "uuid": own, "timestamp": T % 1, "sessionId": "cli", "entrypoint":
                                      "local-agent", "message": {"content": text}, **more}
    root = tmp_path / "app/Claude/local-agent-mode-sessions/a/b"
    put(root / "local_1.json", {"cliSessionId": "cli", "title": "T"})
    put(root / "local_1/audit.jsonl", said("x", "copy"))
    put(root / "local_1/.claude/projects/p/cli.jsonl", {"type": "queue-operation", "operation": "enqueue", "content":
        "/setup", "timestamp": T % 1, "sessionId": "cli"}, said("1", "hello"), said("2", "Continue", isMeta=True), said(
        "3", "<uploaded_files>\n<file><file_path>/m/a.csv</file_path></file>\n</uploaded_files>\nsum it"))
    records, _ = gather(tmp_path, "claude-cowork")
    assert his(records) == ["hello", "sum it"]
    assert records[0]["harness"]["name"] == "claude-cowork" and records[0]["conversation"]["title"] == "T"
    assert records[2]["attachments"][0]["name"] == "a.csv"


def test_antigravity_skips_an_empty_database(tmp_path):
    put(tmp_path / ".gemini/antigravity-cli/conversations/.db")
    records, problems = gather(tmp_path, "antigravity")
    assert records == [] and problems["antigravity: empty databases"] == 1


# Shared rules

def test_program_folders_are_not_his(tmp_path):
    put(tmp_path / ".codex/sessions/a.jsonl", meta(cwd="/private/tmp/claude-501/x"), item("i1", "Reply with OK"))
    assert gather(tmp_path, "codex")[0][0]["author"]["kind"] == "script"


def test_a_later_home_adds_only_what_is_missing(tmp_path):
    put(tmp_path / "live/.codex/sessions/a.jsonl", meta(), item("i1", "both"))
    put(tmp_path / "old/.codex/sessions/a.jsonl", meta(), item("i1", "both"), item("i2", "gone", 4))
    records, added = collect([tmp_path / "live", tmp_path / "old"], "m", ["codex"], collections.Counter())
    assert his(records) == ["both", "gone"] and added == {"codex": [1, 1]}
