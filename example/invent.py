"""Write story.py into made-up home folders, in the files that each tool really keeps, for the readers to find."""

import datetime
import json
import sqlite3
import uuid

from hpai.snapshot import appdata_dir
from story import CHATS

UTC = datetime.timezone.utc


def own_id(*parts):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "/".join(map(str, parts))))


def stamp(when):
    return when.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (when.microsecond // 1000)


def ms(when):
    return int(when.timestamp() * 1000)


def lines(path, rows, more=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a" if more else "w", encoding="utf-8") as fh:
        fh.writelines(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)


def database(path, tables):
    """`tables` maps the text of a CREATE TABLE to its rows. The table is made only once."""
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    with db:
        for table, rows in tables.items():
            db.execute("CREATE TABLE IF NOT EXISTS " + table)
            for row in rows:
                db.execute("INSERT INTO %s VALUES (%s)" % (table.split(" ")[0], ",".join("?" * len(row))), row)
    db.close()


def claude_code(home, chat):
    folder, session = home / ".claude" / "projects" / ("-work-" + chat["project"]), chat["id"]
    base = {"sessionId": session, "entrypoint": "claude-desktop", "version": "2.1.300", "cwd": "/work/" + chat["project"]}
    rows = [{"type": "ai-title", "aiTitle": chat["title"]}]
    for n, (when, who, words, more) in enumerate(chat["messages"]):
        said = {**base, "type": "user", "uuid": own_id(session, n), "timestamp": stamp(when),
                "message": {"role": "user", "content": words}}
        if who == "subagent":
            lines(folder / session / "subagents" / ("agent-%d.jsonl" % n), [{**said, "isSidechain": True}])
            continue
        if more.get("queued"):   # sent while Claude was busy, delivered two minutes later
            rows.append({**base, "type": "queue-operation", "operation": "enqueue", "timestamp": stamp(when), "content": words})
            said["timestamp"] = stamp(when + datetime.timedelta(minutes=2))
        if who == "me":
            said["origin"] = {"kind": "human"}
        rows += [said, {**base, "type": "assistant", "timestamp": said["timestamp"], "message": {
            "role": "assistant", "model": chat["model"], "content": []}}]
    lines(folder / (session + ".jsonl"), rows)


def codex(home, chat):
    rows = [{"type": "session_meta", "payload": {"id": chat["id"], "cwd": "/work/" + chat["project"], "source": "vscode"}}]
    for n, (when, who, words, more) in enumerate(chat["messages"]):
        turn = own_id(chat["id"], "turn", n)
        rows += [
            {"type": "event_msg", "payload": {"type": "task_started", "turn_id": turn, "turn_attribution": {
                "turn_trigger": more.get("trigger", "composer")}}},
            {"type": "turn_context", "payload": {"turn_id": turn, "model": chat["model"]}},
            {"type": "event_msg", "timestamp": stamp(when), "payload": {"type": "item_completed", "turn_id": turn, "item": {
                "type": "UserMessage", "id": own_id(chat["id"], n), "content": [{"type": "text", "text": words}]}}}]
    lines(home / ".codex" / "sessions" / ("rollout-%s.jsonl" % chat["id"]), rows)
    lines(home / ".codex" / "session_index.jsonl", [{"id": chat["id"], "thread_name": chat["title"]}], more=True)


def opencode(home, chat):
    sessions, messages, parts = [], [], []
    for n, (when, who, words, more) in enumerate(chat["messages"]):
        session = chat["id"] if who != "subagent" else own_id(chat["id"], "child", n)
        if not any(s[0] == session for s in sessions):
            sessions.append((session, chat["id"] if session != chat["id"] else None, chat["title"], "/work/" + chat["project"], "2.0"))
        own = own_id(chat["id"], n)
        messages.append((own, session, ms(when), json.dumps(
            {"role": "user", "time": {"created": ms(when)}, "model": {"modelID": chat["model"]}})))
        parts.append((own + "p", own, ms(when), json.dumps({"type": "text", "text": words})))
    database(home / ".local" / "share" / "opencode" / "opencode.db", {
        "session (id, parent_id, title, directory, version)": sessions,
        "message (id, session_id, time_created, data)": messages, "part (id, message_id, time_created, data)": parts})


def hermes(home, chat):
    rows = []
    for n, (when, who, words, more) in enumerate(chat["messages"]):
        words += "\n\n[Image attached at: /work/%s]" % more["image"] if "image" in more else ""
        rows.append((chat["id"], "user", words, when.timestamp(), 1, 0, None, own_id(chat["id"], n)))
    database(home / ".hermes" / "state.db", {
        "sessions (id, source, parent_session_id, cwd, model, title)": [
            (chat["id"], "desktop", None, "/work/" + chat["project"], chat["model"], chat["title"])],
        "messages (id INTEGER PRIMARY KEY, session_id, role, content, timestamp, active, compacted, display_kind, message_uid)": []})
    db = sqlite3.connect(home / ".hermes" / "state.db")
    with db:
        db.executemany("INSERT INTO messages (session_id, role, content, timestamp, active, compacted, display_kind, message_uid) "
                       "VALUES (?,?,?,?,?,?,?,?)", rows)
    db.close()


def gemini_cli(home, chat):
    messages = []
    for when, who, words, more in chat["messages"]:
        messages += [{"type": "user", "content": words, "timestamp": stamp(when)}, {"type": "gemini", "model": chat["model"], "content": ""}]
    path = home / ".gemini" / "tmp" / chat["project"] / "chats" / ("session-%s.json" % chat["id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"sessionId": chat["id"], "messages": messages}), encoding="utf-8")


def cursor(home, chat):
    rows, order = [], []
    for n, (when, who, words, more) in enumerate(chat["messages"]):
        own = own_id(chat["id"], n)
        order.append({"bubbleId": own})
        rows.append(("bubbleId:%s:%s" % (chat["id"], own), json.dumps({
            "type": 1, "text": words, "createdAt": stamp(when), "modelInfo": {"modelName": chat["model"]}})))
    rows.append(("composerData:" + chat["id"], json.dumps({
        "name": chat["title"], "createdAt": ms(chat["messages"][0][0]), "fullConversationHeadersOnly": order,
        "workspaceIdentifier": {"uri": {"path": "/work/" + chat["project"]}}})))
    database(appdata_dir(home) / "Cursor" / "User" / "globalStorage" / "state.vscdb", {"cursorDiskKV (key, value)": rows})


def antigravity(home, chat):
    """Its databases hold protobuf; this writes only the few numbered fields that the reader looks at."""
    def number(value):
        out = b""
        while value > 127:
            out, value = out + bytes([value & 127 | 128]), value >> 7
        return out + bytes([value])

    def field(at, value):
        if isinstance(value, int):
            return number(at << 3) + number(value)
        value = value.encode() if isinstance(value, str) else value
        return number(at << 3 | 2) + number(len(value)) + value
    root = home / ".gemini" / "antigravity"
    steps = [(2 * n, 14, field(5, field(1, field(1, int(when.timestamp())))) + field(19, field(2, words)))
             for n, (when, who, words, more) in enumerate(chat["messages"])]
    database(root / "conversations" / (chat["id"] + ".db"), {
        "steps (idx, step_type, step_payload)": steps,
        "gen_metadata (data)": [(field(1, field(21, chat["model"])),)],
        "trajectory_metadata_blob (data)": [(field(1, "file:///work/" + chat["project"]),)]})
    database(root / "conversation_summaries.db", {"conversation_summaries (conversation_id, title)": [(chat["id"], chat["title"])]})


WRITERS = {"claude-code": claude_code, "codex": codex, "opencode": opencode, "hermes": hermes, "gemini-cli": gemini_cli,
           "cursor": cursor, "antigravity": antigravity}


def write_homes(folder):
    """One home folder for each computer in the story. Returns {computer: folder}."""
    homes = {}
    for number, (tool, machine, project, title, model, began, messages) in enumerate(CHATS):
        began = datetime.datetime.fromisoformat(began).replace(tzinfo=UTC)
        homes[machine] = folder / machine
        chat = {"id": own_id("chat", number), "project": project, "title": title, "model": model, "messages": [
            (began + datetime.timedelta(minutes=after, seconds=(7 * n + 13 * number) % 60), who, words, *(more or ({},)))
            for n, (after, who, words, *more) in enumerate(messages)]}
        WRITERS[tool](homes[machine], chat)
    return homes
