import gzip
import json

import pytest

from hpai import claude_code

AT = "2026-08-01T00:00:%02d.000Z"
HUMAN = {"origin": {"kind": "human"}, "promptSource": "sdk"}


def user(uuid, content, at=0, **more):
    return {"type": "user", "uuid": uuid, "timestamp": AT % at, "sessionId": "s", "version": "2.1.300",
            "entrypoint": "claude-desktop", "cwd": "/Users/x/develop/proj/.claude/worktrees/w1",
            "message": {"role": "user", "content": content}, **more}


def reply(at=1, model="claude-x", *blocks):
    return {"type": "assistant", "timestamp": AT % at, "message": {"model": model, "content": list(blocks)}}


def queued(uuid, prompt, at=0, **more):
    return {"type": "attachment", "uuid": "a-" + uuid, "timestamp": AT % at, "sessionId": "s", "attachment": {
        "type": "queued_command", "commandMode": "prompt", "source_uuid": uuid, "prompt": prompt,
        "timestamp": AT % at, **more}}


def write(root, *entries, name="p/s.jsonl"):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
    return path


def run(tmp_path, *entries, name="p/s.jsonl"):
    root = tmp_path / "projects"
    path = write(root, *entries, name=name)
    problems = claude_code.collections.Counter()
    written = claude_code.read_written([path], problems)
    queue = claude_code.Queue()
    records = claude_code.records_of(path, name, "m", written, {}, problems, queue)
    return records + claude_code.lost_records(queue, "m", written, {})


def kinds(records):
    return [r["author"]["kind"] for r in records]


@pytest.mark.parametrize("text, more, kind", [
    ("please fix it", HUMAN, "me"),
    ("please fix it", {}, "me"),
    ("<b>bold</b> is html", HUMAN, "me"),
    ('<cross-session-message from="x">hi</cross-session-message>', HUMAN, "other-session"),
    ('<system-reminder>w</system-reminder>\n<cross-session-message from="x">hi', HUMAN, "other-session"),
    ('<artifact-view-context artifact="a">\n{}\n</artifact-view-context>\nplease fix it', HUMAN, "me"),
    ('<scheduled-task name="x">go</scheduled-task>', HUMAN, "scheduled"),
    ('<scheduled-task name="x">go</scheduled-task>', {"origin": {"kind": "task-notification"}}, "scheduled"),
    ("<task-notification>done", {"origin": {"kind": "task-notification"}}, "notification"),
    ("hello", {"isMeta": True, "origin": {"kind": "peer"}}, "other-session"),
    ("hello", {"isMeta": True}, "notification"),
    ("hello", {"isSidechain": True}, "subagent"),
    ("a summary", {"isCompactSummary": True}, "notification"),
    ("[Request interrupted by user]", {}, "notification"),
    ("hello", {"entrypoint": "sdk-py"}, "script"),
    ("hello", {"textNotTyped": True, **HUMAN}, "unknown"),
    ("<new-kind-of-notice>x", HUMAN, "unknown"),
    ("", HUMAN, "unknown"),
])
def test_who_wrote_it(tmp_path, text, more, kind):
    assert kinds(run(tmp_path, user("u", text, **more))) == [kind]


def test_suggested_replies_he_picked_are_not_his_words(tmp_path):
    offer = {"type": "tool_use", "name": "mcp__ccd_turn__wrap_up", "input": {"actions": [{"label": "Yes, build it"}]}}
    records = run(tmp_path, user("a", "Yes, build it", 0, **HUMAN), reply(1, "claude-x", offer),
                  user("b", "Yes, build it", 2, **HUMAN), user("c", "yes, but smaller", 3, **HUMAN),
                  user("d", "Merge the branch into main.", 4, **HUMAN))
    assert kinds(records) == ["me", "notification", "me", "notification"]


def test_files_of_subagents_are_never_his(tmp_path):
    assert kinds(run(tmp_path, user("u", "hello"), name="p/s/subagents/agent-1.jsonl")) == ["subagent"]


def test_tool_results_are_not_messages(tmp_path):
    result = [{"type": "tool_result", "content": "output"}]
    assert run(tmp_path, user("u", result, toolUseResult={"stdout": "output"})) == []


def test_a_first_prompt_that_claude_wrote_is_not_his(tmp_path):
    long = "Look into the failing build and report what you find, then stop."
    call = {"type": "tool_use", "name": "spawn_task", "input": {"prompt": long}}
    assert kinds(run(tmp_path, reply(1, "claude-x", call), user("u", long, 5, **HUMAN))) == ["other-session"]
    # Claude passing his own words on afterwards does not make them Claude's.
    assert kinds(run(tmp_path, user("u", long, 0, **HUMAN), reply(1, "claude-x", call))) == ["me"]


def test_pasted_text_and_added_blocks_are_split_from_his_words(tmp_path):
    [r] = run(tmp_path, user("u", '<system-reminder>\nworktree\n</system-reminder>\n\nlook:\n'
                             '<pasted_content id="42">\nlog line\n</pasted_content id="42">\n\nwhy?', **HUMAN))
    assert r["prompt"]["text"].split() == ["look:", "why?"]
    assert r["background"] == [{"text": "log line", "basis": "marked"}]


def test_his_own_headings_and_a_joined_message(tmp_path):
    a, b = run(tmp_path, user("a", "BACKGROUND\nold notes\nFOREGROUND\ndo it", **HUMAN),
               user("b", 'no preview\n<cross-session-message from="x">done</cross-session-message>', **HUMAN))
    assert (a["prompt"]["text"], a["background"]) == ("do it", [{"text": "old notes", "basis": "his headings"}])
    assert (b["prompt"]["text"], b["author"]["kind"]) == ("no preview", "me")


def test_a_chat_the_app_never_listed_was_run_by_a_program(tmp_path):
    root = tmp_path / "p"
    path = write(root, user("u", "-\nYou are grading names", **HUMAN))
    read = lambda titles: claude_code.records_of(path, "p/s.jsonl", "m", claude_code.Written(), titles,
                                                 claude_code.collections.Counter(), claude_code.Queue())
    assert kinds(read({"another": "T"})) == ["script"]
    assert kinds(read({"s": "T"})) == kinds(read({})) == ["me"]


def test_commands_are_kept_as_typed_but_not_the_model_picker(tmp_path):
    command = "<command-name>/%s</command-name>\n<command-message>x</command-message>\n<command-args>%s</command-args>"
    compact, model = run(tmp_path, user("a", command % ("compact", "keep the plan")),
                         user("b", command % ("model", "claude-x")))
    assert (compact["prompt"]["text"], compact["author"]["kind"]) == ("/compact keep the plan", "me")
    assert model["author"]["kind"] == "notification"


def test_prompts_sent_while_claude_was_busy(tmp_path):
    records = run(tmp_path,
                  {"type": "queue-operation", "operation": "enqueue", "timestamp": AT % 3, "content": "wait"},
                  queued("q", "also this", 4, origin={"kind": "human"}),
                  queued("o", "also this", 4),
                  queued("m", "from a peer", 4, isMeta=True, origin={"kind": "peer"}),
                  user("u", "wait", 9, **HUMAN), user("v", "wait", 20, **HUMAN))
    assert kinds(records) == ["me", "me", "other-session", "me", "me"]
    assert [r["timestamp"]["utc"] for r in records[3:]] == [AT % 3, AT % 20]


def test_typed_answers_count_and_chosen_options_do_not(tmp_path):
    result = [{"type": "tool_result", "content": "answers"}]
    questions = [{"question": q, "options": [{"label": "Yes, both"}, {"label": "No"}]} for q in "ABCDE"]
    records = run(tmp_path, user("u", result, toolUseResult={
        "questions": questions,
        "annotations": {"E": {}},
        "answers": {"E": "[User dismissed — do not proceed, wait for next instruction]", "A": "Yes, both", "B": "neither, wait", "C": "Yes, both, No", "D": "No, and also mine"}}))
    assert [(r["prompt"]["text"], r["background"][0]["text"]) for r in records] == [
        ("neither, wait", "B"), ("and also mine", "D")]


def test_words_typed_when_refusing_a_tool_call(tmp_path):
    refused = "The user doesn't want to proceed with this tool use. The tool use was rejected."
    [r] = run(tmp_path,
              user("a", [{"type": "tool_result", "content": refused}]),
              user("b", [{"type": "tool_result", "content": refused
                          + " To tell you how to proceed, the user said:\nuse the other file"}]))
    assert r["prompt"]["text"] == "use the other file"


def test_his_message_in_a_project_notice(tmp_path):
    wake = ('<wake reason="mention"><project id="p"><message trigger="true" from="%s" trust="%s" id="cmsg_1" '
            'sent-at="2026-08-01T01:00:00Z">is a &lt; b?</message></project></wake>')
    his, other = run(tmp_path, user("a", wake % ("human", "principal"), textNotTyped=True, **HUMAN),
                     user("b", wake % ("agent", "relay"), **HUMAN))
    assert (his["prompt"]["text"], his["author"]["kind"]) == ("is a < b?", "me")
    assert his["timestamp"]["utc"] == "2026-08-01T01:00:00.000Z"
    assert other["author"]["kind"] == "notification"


def test_a_project_message_with_a_file_in_front(tmp_path):
    [r] = run(tmp_path, user("a", '@"/x/a b.png" @"/x/c.png" <wake reason="mention"><message trigger="true" '
                             'from="human" trust="principal" id="cmsg_1">look\n'
                             ' <attachment kind="image" name="a b.png" id="f"></attachment></message></wake>', **HUMAN))
    assert (r["prompt"]["text"], r["author"]["kind"]) == ("look", "me")
    assert [a["name"] for a in r["attachments"]] == ["a b.png"]


def test_queued_texts_that_never_became_a_message(tmp_path):
    enqueue = lambda text, at: {"type": "queue-operation", "operation": "enqueue", "sessionId": "s",
                                "timestamp": AT % at, "content": text}
    command = "<command-name>/compact</command-name><command-args></command-args>"
    records = run(tmp_path, enqueue("/compavt", 1), enqueue("/compact", 2), enqueue("<task-notification>x", 3),
                  enqueue("sent", 4), user("u", command, 5), user("v", "sent", 6, **HUMAN))
    assert [r["prompt"]["text"] for r in records] == ["/compact", "sent", "/compavt"]
    assert records[2]["conversation"]["id"] == "s"


def test_model_title_project_and_image(tmp_path):
    image = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "aGk="}}
    [r] = run(tmp_path, user("u", [{"type": "text", "text": "see"}, image], **HUMAN), reply(1, "<synthetic>"),
              reply(2), {"type": "ai-title", "aiTitle": "T"}, reply(3, "claude-later"))
    assert r["model"] == {"name": "claude-x", "basis": "reply"}
    assert (r["conversation"]["title"], r["conversation"]["project"]) == ("T", "proj")
    assert (r["attachments"][0]["mime"], r["attachments"][0]["bytes"]) == ("image/png", 2)


def test_roots_are_merged_and_only_his_prompts_are_exported(tmp_path, capsys):
    live, old = tmp_path / "live", tmp_path / "old"
    write(live, user("a", "one", **HUMAN), user("x", "note", isMeta=True))
    write(live, user("a", "one", **HUMAN), name="p/copy.jsonl")
    write(old, user("a", "one", **HUMAN), user("b", "deleted since", **HUMAN))
    out = tmp_path / "out.jsonl.gz"
    claude_code.main(["--machine", "m", "--root", str(live), "--root", str(old),
                      "--db", str(tmp_path / "x.db"), "--export", str(out)])
    report = json.loads(capsys.readouterr().out)
    assert (report["his"], report["records"]) == (2, 3)
    with gzip.open(out, "rt", encoding="utf-8") as fh:
        records = [json.loads(line) for line in fh]
    assert [r["prompt"]["text"] for r in records] == ["one", "deleted since"]
    assert len(records[0]["seenIn"]) == 2
