"""Import the prompts a person typed in Codex, opencode, Antigravity, Hermes, Gemini CLI and Cowork.

    python3 -m hpai.small_tools --machine <name> --db <file> [--tool <name>]... \\
        [--home <folder>]... [--export <file.jsonl.gz>] [--sample <file>]

Run it on the computer that holds the records. They are only read; databases are copied to a
temporary folder first. Without --home it reads the user's own home folder. A snapshot's `files`
folder works as a home too: the first home wins, and later ones add only the prompts it lacks.
The report has counts only, never prompt text.
"""

import argparse
import base64
import binascii
import collections
import contextlib
import gzip
import hashlib
import html
import json
import re
import shutil
import sqlite3
import subprocess
import tempfile
import uuid
from pathlib import Path
from urllib.parse import unquote

from hpai import claude_code, store
from hpai.cursor import between, from_iso, from_ms, iso, last_part, month_of, words_of
from hpai.common import NAMESPACE, refs_of, write_sample
from hpai.common import split_background
from hpai.snapshot import appdata_dir, backup_sqlite

# Folders where only programs and tests run these tools.
PROGRAM_FOLDER = re.compile(r"[/\\]claude-\d+[/\\]|^/(?:private/)?tmp(?:/|$)", re.I)


def kind(name, reason):
    return {"kind": name, "reason": reason}


HIS = kind("me", "typed by hand; no sign of a machine")


class Source:
    """One home folder on one computer, and the problems met in it."""

    def __init__(self, home, machine, problems):
        self.home, self.machine, self.problems = Path(home), machine, problems

    def record(self, harness, key, text, when, author, file, raw, *, conversation, title=None, project=None,
               on_thread=True, background=(), attachments=(), model=None, basis=None, surface=None, version=None):
        text, headed = split_background(text.strip())
        background = list(background) + ([{"text": headed, "basis": "his headings"}] if headed else [])
        if author["kind"] == "me":
            if not text:
                author = kind("unknown", "no words, only attachments or pasted text")
            elif project and PROGRAM_FOLDER.search(project):
                author = kind("script", "in a folder where only programs run")
        return {
            "id": str(uuid.uuid5(NAMESPACE, "%s:%s" % (harness, key))),
            "prompt": {"text": text, "refs": refs_of(text)},
            "background": background, "attachments": list(attachments),
            "timestamp": {"utc": iso(when) if when else None, "precision": "ms" if when else "unknown"},
            "harness": {"name": harness, "surface": surface, "version": version},
            "model": {"name": model, "basis": basis if model else None}, "author": author,
            "conversation": {"id": conversation, "title": title or None,
                             "project": last_part(project) if project else None, "onThread": on_thread},
            "seenIn": [{"machine": self.machine, "file": Path(file).relative_to(self.home).as_posix(),
                        "locator": key, "sha256": hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()}],
        }

    @contextlib.contextmanager
    def database(self, path):
        """A connection to a private copy, so that nothing is written beside the original."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            copy = str(Path(folder) / "copy.db")
            backup_sqlite(str(path), copy)
            db = sqlite3.connect(copy)
            db.row_factory = sqlite3.Row
            db.text_factory = lambda raw: raw.decode("utf-8", "replace")
            try:
                yield db
            finally:
                db.close()


def attachment(name=None, mime=None, raw=None):
    return {"name": name, "mime": mime, "bytes": len(raw) if raw is not None else None,
            "sha256": hashlib.sha256(raw).hexdigest() if raw is not None else None, "stored": False}


def columns_of(db, table):
    return {row[1] for row in db.execute('PRAGMA table_info("%s")' % table)}


# --- Codex ---------------------------------------------------------------------------------------

# The app puts files, pastes and browser state ahead of his words, which follow this heading.
CODEX_ADDED = re.compile(r"\s*(?:#{1,2} (?:Files|Context|Images|Selected|Applications|In app browser|Referenced ChatGPT conversation)\b|<[a-z][\w-]*[\s>])")
CODEX_REQUEST = re.compile(r"^## My request(?: for Codex)?:[ \t]*\n?", re.M)
CODEX_FILE = re.compile(r"^## (.+?): (/.+|[A-Za-z]:[\\/].+)$", re.M)
CODEX_PASTE = re.compile(r"[^\s\"'`(]*[\\/]attachments[\\/]([0-9a-f-]{36})[\\/]([^\n\"'`)]+?\.txt)")
CODEX_CONTEXT = ("<environment_context>", "<recommended_plugins>", "# AGENTS.md instructions", "<user_instructions>",
                 "<permissions", "<turn_aborted>", "<skill>", "<INSTRUCTIONS>", "<subagent_notification>")
CODEX_ANSWER = re.compile(r"\s*<send_user_message_question_reply>(.*)</send_user_message_question_reply>\s*", re.S)
IMAGE_MARK = re.compile(r"</?image\b[^>]*>")
UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
HIS_TRIGGERS = (None, "composer")


def lines_of(path, problems):
    """The text lines of a .jsonl or .jsonl.zst file."""
    if path.suffix != ".zst":
        with open(path, encoding="utf-8", errors="replace") as fh:
            yield from fh
        return
    try:
        from compression import zstd   # Python 3.14
    except ImportError:
        try:
            import zstandard as zstd   # the same `open` call, installed with pip
        except ImportError:
            zstd = None
    if zstd:
        with zstd.open(path, "rt", encoding="utf-8", errors="replace") as fh:
            yield from fh
    elif shutil.which("zstd"):
        done = subprocess.run(["zstd", "-dcq", str(path)], stdout=subprocess.PIPE, check=True)
        yield from done.stdout.decode("utf-8", "replace").split("\n")
    else:
        problems["compressed files not read: no zstd here"] += 1


def codex_text(content):
    return "\n".join(part.get("text") or "" for part in content or []
                     if isinstance(part, dict) and part.get("type") in ("text", "input_text"))


def codex_split(text, codex_home):
    """(his words, pasted parts, attached files)."""
    background, files = [], []
    heads = list(CODEX_REQUEST.finditer(text)) if CODEX_ADDED.match(text) else []
    if heads:
        before, text = text[:heads[0].start()], text[heads[0].end():]
        pasted = set()
        for folder, name in CODEX_PASTE.findall(before):
            path = codex_home / "attachments" / folder / name
            pasted.add(name)
            if path.is_file():
                background.append({"text": path.read_text(encoding="utf-8", errors="replace"), "basis": "marked"})
        files = [attachment(name) for name, path in CODEX_FILE.findall(before) if last_part(path) not in pasted]
    return text, background, files


def codex_author(text, trigger, meta):
    source = meta.get("source")
    if isinstance(source, dict) or meta.get("thread_source") == "subagent" or meta.get("agent_role"):
        return kind("subagent", "thread started by another agent")
    if source == "exec" or meta.get("originator") == "codex_exec":
        return kind("script", "sent by a program")
    if trigger not in HIS_TRIGGERS:
        return kind("scheduled" if "automation" in trigger else "other-session", "turn started by %s" % trigger)
    if text.lstrip().startswith(CODEX_CONTEXT):
        return kind("notification", "text the app added")
    if text.lstrip().startswith("## Referenced ChatGPT conversation"):
        return kind("unknown", "chat handed over from ChatGPT, which words the first message")
    return HIS


def codex_plain(text):
    """Without the Markdown escapes that the app's text box adds to what he typed."""
    if "```" in text or re.search(r"\b[A-Za-z]:\\", text):
        return text   # a backslash may be his own there
    text = re.sub(r"\[(https?://[^\]\s]+)\]\(\1\)", r"\1", text)
    text = re.sub(r"\\([\\`*_{}\[\]()#+.!~<>@|&-])", r"\1", re.sub(r"\\(?=\n|$)", "", text))
    return re.sub(r"&#x[0-9A-Fa-f]+;", lambda code: html.unescape(code.group()), text)


def codex_answers(text, options=()):
    """(what he typed in a question form, the questions). An offered option that he picked is not his wording."""
    try:
        rows = json.loads(text)
    except ValueError:
        return text, []
    typed = [row for row in rows if row.get("answer") and row["answer"] not in options]
    return ("\n".join(row["answer"] for row in typed),
            [{"text": row["question"], "basis": "question"} for row in typed if row.get("question")])


def codex_options(arguments):
    """The options in one call of the question form."""
    with contextlib.suppress(ValueError, AttributeError, TypeError):
        for question in json.loads(arguments).get("questions") or []:
            yield from (o if isinstance(o, str) else o.get("label") for o in question.get("options") or [])


def codex_mark_replaced(files):
    """He can go back in a thread and send something else; the app then starts a new file for the thread.

    `files` is [(thread, segment, history_base, [(ordinal, record)])], oldest first.
    """
    for at, (thread, _, base, _) in enumerate(files):
        for other, segment, _, rows in files[:at]:
            if other != thread or (base and segment != base.get("thread_id")):
                continue
            for ordinal, record in rows:
                if not base or (ordinal or 0) >= base.get("end_ordinal_exclusive", 0):
                    record["conversation"]["onThread"] = False


def read_codex(source):
    root = source.home / ".codex"
    titles = {}
    if (root / "session_index.jsonl").is_file():
        for line in lines_of(root / "session_index.jsonl", source.problems):
            with contextlib.suppress(ValueError):
                row = json.loads(line)
                titles[row.get("id")] = row.get("thread_name")
    paths = {}
    for folder in ("sessions", "archived_sessions"):
        for path in sorted((root / folder).rglob("*.jsonl*")):
            if path.suffix in (".jsonl", ".zst"):
                paths.setdefault(path.name.removesuffix(".zst"), path)
    files = []
    for path in paths.values():
        found = codex_session(source, root, path, titles)
        if found:
            files.append(found)
    codex_mark_replaced(files)
    for *_, rows in files:
        yield from (record for _, record in rows)


def codex_session(source, root, path, titles):
    meta, triggers, models, found = {}, {}, {}, collections.defaultdict(list)
    turn, options = None, set()
    for number, line in enumerate(lines_of(path, source.problems)):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            source.problems["codex: unreadable lines"] += 1
            continue
        body, sort = entry.get("payload") or {}, entry.get("type")
        if sort == "session_meta":
            meta = meta or body
        elif sort == "turn_context":
            turn = body.get("turn_id") or turn
            models[turn] = body.get("model")
        elif sort == "event_msg" and body.get("type") == "task_started":
            turn = body.get("turn_id") or turn
            triggers[turn] = (body.get("turn_attribution") or {}).get("turn_trigger")
        elif sort == "event_msg" and body.get("type") == "item_completed":
            item = body.get("item") or {}
            if item.get("type") == "UserMessage":
                images = [last_part(c["path"]) for c in item.get("content") or [] if c.get("path")]
                found["item"].append((body.get("turn_id") or turn, item.get("id"), codex_text(item.get("content")),
                                      images, entry, line))
        elif sort == "event_msg" and body.get("type") == "user_message":
            images = [last_part(p) for p in body.get("local_images") or [] if isinstance(p, str)]
            found["event"].append((turn, None, body.get("message") or "", images, entry, line))
        elif sort == "response_item" and body.get("type") == "function_call" and "user_input" in (body.get("name") or ""):
            options.update(codex_options(body.get("arguments")))
        elif sort == "response_item" and body.get("type") == "message" and body.get("role") == "user":
            passed = body.get("internal_chat_message_metadata_passthrough") or {}
            images = [None for c in body.get("content") or [] if c.get("type") == "input_image"]
            found["response"].append((passed.get("turn_id") or turn, body.get("id"), IMAGE_MARK.sub(
                "", codex_text(body.get("content"))).strip(), images, entry, line))
    # A prompt is stored up to three times; the first of these forms holds only prompts.
    form = next((f for f in ("item", "event", "response") if found[f]), None)
    own_ids = UUID.findall(path.name) or [meta.get("id") or meta.get("session_id") or path.name.split(".")[0]]
    session, segment, records = own_ids[0], own_ids[-1], []
    if form is None:
        return session, segment, meta.get("history_base"), records
    source.problems["codex: files read by their %s rows" % form] += 1
    for turn, own, text, images, entry, line in found[form]:
        author = codex_author(text, triggers.get(turn), meta)
        answer = CODEX_ANSWER.fullmatch(text)
        if answer:
            (words, background), files = codex_answers(answer.group(1), options), []
            if author is HIS:
                author = kind("me", "typed as the answer to a question") if words else \
                    kind("notification", "options he picked in a question form")
        else:
            words, background, files = codex_split(text, root)
        listed = {f["name"] for f in files}
        files += [attachment(name) for name in images if name is None or name not in listed]
        key = "%s:%s" % (session, own or entry.get("timestamp"))
        records.append((entry.get("ordinal"), source.record(
            "codex", key, codex_plain(words), from_iso(entry["timestamp"]) if entry.get("timestamp") else None, author, path, line,
            conversation=session, title=titles.get(session), project=meta.get("cwd"), background=background,
            attachments=files, model=models.get(turn), basis="prompt",
            surface="cli" if meta.get("source") == "cli" else "desktop", version=meta.get("cli_version"))))
    return session, segment, meta.get("history_base"), records


# --- opencode ------------------------------------------------------------------------------------

def data_url(url):
    if not (url or "").startswith("data:") or ";base64," not in url:
        return None
    try:
        return base64.b64decode(url.split(";base64,", 1)[1])
    except binascii.Error:
        return None


def read_opencode(source):
    path = source.home / ".local" / "share" / "opencode" / "opencode.db"
    if not path.is_file():
        return
    with source.database(path) as db:
        done = set()
        if columns_of(db, "message"):
            for record in opencode_messages(source, path, db):
                done.add(record["id"])
                yield record
        if columns_of(db, "session_message"):   # versions 2 and later; some databases hold both
            for record in opencode_newer(source, path, db):
                if record["id"] not in done:
                    yield record


def opencode_newer(source, path, db):
    own_columns = columns_of(db, "session_v2")
    sessions = {row["id"]: row for row in db.execute("SELECT * FROM session_v2")}
    for own, session_id, created, data in db.execute(
            "SELECT id, session_id, time_created, data FROM session_message WHERE type = 'user' ORDER BY time_created, id"):
        message, session = json.loads(data), sessions.get(session_id)
        if session is None:
            source.problems["opencode: messages without a session"] += 1
            continue
        if session["parent_id"]:
            author = kind("subagent", "written for a subagent")
        elif "displayText" not in (message.get("metadata") or {}):
            author = kind("script", "sent by a program, not from the app's text box")
        else:
            author = HIS
        files = [attachment(f.get("name") or f.get("filename"), f.get("mime"), data_url(f.get("uri") or f.get("url")))
                 for f in message.get("files") or [] if isinstance(f, dict)]
        model = json.loads(session["model"] or "{}") if "model" in own_columns else {}
        yield source.record(
            "opencode", own, message.get("text") or "", from_ms((message.get("time") or {}).get("created") or created),
            author, path, data, conversation=session_id, title=session["title"], project=session["directory"],
            attachments=files, model=model.get("modelID") or model.get("id"), basis="chat",
            version=session["version"] if "version" in own_columns else None)


def opencode_messages(source, path, db):
    sessions = {row["id"]: row for row in db.execute(
        "SELECT id, parent_id, title, directory, version FROM session")}
    parts = collections.defaultdict(list)
    for message, data in db.execute("SELECT message_id, data FROM part ORDER BY time_created, id"):
        parts[message].append(data)
    for own, session_id, created, data in db.execute(
            "SELECT id, session_id, time_created, data FROM message ORDER BY time_created, id"):
        message, session = json.loads(data), sessions.get(session_id)
        if message.get("role") != "user" or session is None:
            continue
        texts, files, machine = [], [], 0
        for part in map(json.loads, parts[own]):
            if part.get("type") == "text":
                if part.get("synthetic") or part.get("ignored"):
                    machine += 1
                else:
                    texts.append(part.get("text") or "")
            elif part.get("type") == "file":
                files.append(attachment(part.get("filename"), part.get("mime"), data_url(part.get("url"))))
        if session["parent_id"]:
            author = kind("subagent", "written for a subagent")
        elif not texts and (machine or not files):
            author = kind("notification", "text the app added")
        else:
            author = HIS
        yield source.record(
            "opencode", own, "\n".join(texts), from_ms((message.get("time") or {}).get("created") or created),
            author, path, data, conversation=session_id, title=session["title"], project=session["directory"],
            attachments=files, model=(message.get("model") or {}).get("modelID"), basis="prompt",
            version=session["version"])


# --- Antigravity ---------------------------------------------------------------------------------

USER_STEP = 14
REQUEST = re.compile(r"<USER_REQUEST>\n?(.*?)\n?</USER_REQUEST>", re.S)


def varint(data, at):
    value = shift = 0
    while True:
        byte = data[at]
        at += 1
        value |= (byte & 0x7F) << shift
        if byte < 0x80:
            return value, at
        shift += 7
        if shift > 63:
            raise ValueError("not a protobuf number")


def fields_in(data):
    """{field number: [values]} of one protobuf message, without knowing its schema."""
    found, at = collections.defaultdict(list), 0
    while at < len(data):
        tag, at = varint(data, at)
        wire = tag & 7
        if wire == 0:
            value, at = varint(data, at)
        else:
            if wire == 2:
                size, at = varint(data, at)
            elif wire in (1, 5):
                size = 8 if wire == 1 else 4
            else:
                raise ValueError("not a protobuf message")
            if at + size > len(data):
                raise ValueError("cut off")
            value, at = data[at:at + size], at + size
        found[tag >> 3].append(value)
    return found


def dig(data, *path):
    """Every value at a path of field numbers."""
    values = [data]
    for number in path:
        values = [v for data in values if isinstance(data, bytes) for v in fields_in(data).get(number, ())]
    return values


def utf8(values):
    return [v.decode("utf-8", "replace") for v in values if isinstance(v, bytes)]


def step_of(payload):
    """(words, whether they are complete, time in seconds, images) of one of his steps."""
    whole = utf8(dig(payload, 19, 2))
    items = dig(payload, 19, 3)
    words = "".join(whole) or "".join("".join(utf8(dig(item, 1))) for item in items)
    complete = bool(whole and whole[0]) or all(dig(item, 1) for item in items)
    seconds, nanos = dig(payload, 5, 1, 1), dig(payload, 5, 1, 2)
    images = [attachment((utf8(dig(i, 4)) or [None])[0], (utf8(dig(i, 1)) or [None])[0])
              for i in dig(payload, 19, 9)]
    return words, complete, seconds[0] + (nanos[0] if nanos else 0) / 1e9 if seconds else None, images


def read_transcript(path):
    """([(step, time, words, raw line)] of his prompts, [(step, model)] of the replies)."""
    his, models = [], []
    if path.is_file():
        for line in lines_of(path, {}):
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("type") == "USER_INPUT" and row.get("source") == "USER_EXPLICIT":
                inner = REQUEST.search(row.get("content") or "")
                when = from_iso(row["created_at"]).timestamp() if row.get("created_at") else None
                his.append((row.get("step_index"), when, inner.group(1) if inner else "", line))
            elif row.get("model"):
                models.append((row.get("step_index"), row["model"]))
    return his, models


def read_antigravity(source):
    seen = set()
    gemini = source.home / ".gemini"
    for folder in sorted(gemini.glob("antigravity*")):
        titles = antigravity_titles(source, folder / "conversation_summaries.db")
        for path in sorted((folder / "conversations").glob("*.db")):
            if path.stem not in seen:
                seen.add(path.stem)
                yield from antigravity_chat(source, folder, path, titles)
        unread = {p.stem for p in (folder / "conversations").glob("*.pb")} - seen
        for chat, records in antigravity_index(source, folder, unread, titles):
            seen.add(chat)
            yield from records
    left = {p.stem for p in gemini.glob("antigravity*/conversations/*.pb")} - seen
    if left:
        source.problems["antigravity: chats only in unreadable .pb files"] += len(left)


def clock(value):
    """A time that may be stored as text or as seconds, milliseconds, microseconds or nanoseconds."""
    if isinstance(value, str) and not value.isdigit():
        with contextlib.suppress(ValueError):
            return from_iso(value)
        return None
    value = float(value or 0)
    while value > 1e11:
        value /= 1000
    return from_ms(value * 1000) if value > 1e9 else None


def antigravity_index(source, folder, chats, titles):
    """(chat, records) for chats whose own file is encrypted: the search index still has every prompt."""
    path = folder / "conversation_summaries.db"
    if not chats or not path.is_file():
        return
    with source.database(path) as db:
        if "user_step_byte_offsets" not in columns_of(db, "conversations_fts"):
            return
        summaries = {row["conversation_id"]: row for row in db.execute("SELECT * FROM conversation_summaries")}
        rows = collections.defaultdict(list)
        for row in db.execute("SELECT conversation_id, chunk_index, user_body, user_step_byte_offsets "
                              "FROM conversations_fts"):
            if row["conversation_id"] in chats and int(row["chunk_index"]) >= 0:
                rows[row["conversation_id"]].append(row)
    for chat in sorted(rows):
        texts = collections.defaultdict(str)
        for row in sorted(rows[chat], key=lambda r: int(r["chunk_index"])):
            body, cuts = (row["user_body"] or "").encode(), json.loads(row["user_step_byte_offsets"] or "[]")
            ends = [at for _, at in cuts[1:]] + [len(body)]
            for (step, start), end in zip(cuts, ends):
                texts[step] += body[start:end].decode("utf-8", "replace")
        summary = summaries.get(chat)
        first = last = None
        if summary:
            last = clock(summary["last_user_input_time"])
            with contextlib.suppress(ValueError, IndexError):
                first = clock((dig(bytes(summary["raw_summary"] or b""), 7, 1) or [0])[0])
        records = []
        for step, text in sorted(texts.items()):
            record = source.record(
                "antigravity", "%s:step-%s" % (chat, step), text, None, antigravity_author(text), path, text, conversation=chat,
                project=folder_in(summary),
                title=titles.get(chat), surface=variant_of(folder))
            if step == max(texts) and last:
                record["timestamp"] = {"utc": iso(last), "precision": "ms", "basis": "last input in the chat"}
            elif first or last:
                record["timestamp"] = {**between(first, last), "basis": "from the chat's start to its last input"}
            records.append(record)
        source.problems["antigravity: encrypted chats read from the search index"] += 1
        yield chat, records


def folder_in(summary):
    with contextlib.suppress(TypeError, ValueError, IndexError):   # no summary, no such column, or an empty list
        return unquote(json.loads(summary["workspace_uris"])[0].removeprefix("file://"))
    return None


def variant_of(folder):
    return folder.name.removeprefix("antigravity").strip("-") or "desktop"


def antigravity_titles(source, path):
    if not path.is_file():
        return {}
    with source.database(path) as db:
        have = columns_of(db, "conversation_summaries")
        if not {"conversation_id", "title"} <= have:
            source.problems["antigravity: no titles read"] += 1
            return {}
        return dict(db.execute("SELECT conversation_id, title FROM conversation_summaries").fetchall())


def antigravity_chat(source, folder, path, titles):
    chat, variant = path.stem, variant_of(folder)
    logged, replies = read_transcript(
        folder / "brain" / chat / ".system_generated" / "logs" / "transcript_full.jsonl")
    with source.database(path) as db:
        if not columns_of(db, "steps"):
            source.problems["antigravity: empty databases"] += 1
            return
        steps = db.execute("SELECT idx, step_payload FROM steps WHERE step_type = ? ORDER BY idx",
                           (USER_STEP,)).fetchall()
        names = {name for (data,) in db.execute("SELECT data FROM gen_metadata") if data
                 for name in antigravity_models(data)}
        child = any(antigravity_parent(row) != chat for row in db.execute("SELECT * FROM parent_references")) \
            if columns_of(db, "parent_references") else False
        places = [found for (data,) in db.execute("SELECT data FROM trajectory_metadata_blob") if data
                  for found in re.findall(rb"file://(/[^\x00-\x1f\"]+)", bytes(data))] \
            if "data" in columns_of(db, "trajectory_metadata_blob") else []
    project = unquote(places[0].decode("utf-8", "replace")) if places else None
    found, matched = [], set()
    for index, payload in steps:
        try:
            words, complete, when, images = step_of(bytes(payload or b""))
        except (ValueError, IndexError):
            source.problems["antigravity: steps not read"] += 1
            words, complete, when, images = "", False, None, []
        # The transcript has mentions of files spelled out, which the step stores apart.
        near = [n for n, row in enumerate(logged) if n not in matched and row[0] == index
                and (when is None or row[1] is None or abs(row[1] - when) < 1.5)]
        if near:
            matched.add(near[0])
            if not complete or not words:
                words = logged[near[0]][2]
            when = when or logged[near[0]][1]
        found.append((index, when, words, images, hashlib.sha256(bytes(payload or b"")).hexdigest(), True))
    # An edited prompt loses its step, but the transcript keeps the first wording.
    found += [(index, when, words, [], line, False) for n, (index, when, words, line) in enumerate(logged)
              if n not in matched]
    for index, when, words, images, raw, on_thread in found:
        after = [name for step, name in replies if step is not None and index is not None and step > index]
        model, basis = (after[0], "reply") if after else (names.copy().pop(), "chat") if len(names) == 1 else (None, None)
        author = kind("subagent", "chat started by another agent") if child else \
            kind("script", "one-line tests sent through the command line") if variant == "cli" else antigravity_author(words)
        yield source.record(
            "antigravity", "%s:%s" % (chat, int(when) if when else "step-%s" % index), words,
            from_ms(when * 1000) if when else None, author, path, raw, conversation=chat, title=titles.get(chat),
            project=project, on_thread=on_thread, attachments=images, model=model, basis=basis, surface=variant)


def antigravity_parent(row):
    """The chat that a parent reference points to. A chat can point to itself, perhaps after he edits a prompt."""
    with contextlib.suppress(ValueError, IndexError):
        return next(iter(utf8(dig(bytes(row["data"] or b""), 6))), None)
    return None


def antigravity_author(words):
    if words.strip().startswith("This is a system-generated message"):
        return kind("notification", "text Antigravity wrote itself")
    if words.strip() == "Continue":
        return kind("unknown", "always the same word, so perhaps Antigravity's button")
    return HIS


def antigravity_models(data):
    try:
        names = [[n for n in utf8(dig(bytes(data), 1, number)) if n] for number in (21, 19)]
        return names[0] or names[1]
    except (ValueError, IndexError):
        return []


# --- Hermes --------------------------------------------------------------------------------------

HERMES_MACHINE = re.compile(
    r"\s*(?:\[(?:IMPORTANT:|ASYNC DELEGATION|System:|SYSTEM:|CONTEXT COMPACTION|INTERNAL NOTIFICATION"
    r"|Your active task list was preserved)"
    r"|You've reached the maximum number of tool-calling iterations"
    r"|Your previous final response was rejected by the output contract)")
# What Hermes adds before and after his words.
HERMES_IMAGES = tuple(re.compile(r"\s*\[The user (?:sent an image~|attached an image:)%s" % rest, re.S) for rest in (
    r"(?:(?!\[The user sent an image~).)*?\[If you need a closer look, use vision_analyze[^\]]*\]", r".*?\](?=\s*\n|\s*$)"))
HERMES_AFTER = re.compile(r"\n*^--- (?:Attached Context|Context Warnings) ---$.*", re.S | re.M)
HERMES_FILE = re.compile(r"\n*\[Image attached at: ([^\]\n]+)\]")
HERMES_MENTION = re.compile(r"\n*^@image:(?:`([^`\n]+)`|(\S+))[ \t]*$", re.M)
# Notes that Hermes adds to his message: hints beside an image, placeholders for one, and lists after the words.
HERMES_NOTE = re.compile(
    r"^\[(?:You can examine it with vision_analyze|Examine it with the vision_analyze tool) using image_url: [^\]\n]*\]\s*"
    r"|\n*^\[(?:screenshot(?: detail=\w+)?|Attached image — stripped after compression)\][ \t]*$"
    r"|\n*^\[(?:System: The skills available in this conversation changed"
    r"|Your active task list was preserved across context compression\]).*", re.S | re.M)
HERMES_CAPTION = "What do you see in this image?"   # what Hermes sends when he adds an image and no words


def hermes_split(text):
    """(his words, attached files)."""
    text, files = HERMES_AFTER.sub("", text), []
    while found := next(filter(None, (pattern.match(text) for pattern in HERMES_IMAGES)), None):
        text = text[found.end():]
        files.append(attachment())
    text = HERMES_NOTE.sub("", text)
    named = [attachment(last_part(p)) for p in HERMES_FILE.findall(text)]
    named += [attachment(last_part(a or b)) for a, b in HERMES_MENTION.findall(text)]
    text = HERMES_MENTION.sub("", HERMES_FILE.sub("", text)).strip()
    return "" if text == HERMES_CAPTION and (named or files) else text, named or files


def hermes_copies(rows):
    """Rows that compaction wrote again with its own time: different texts in one moment, which no one can type."""
    chats = collections.defaultdict(list)
    for row in rows:
        chats[row["session_id"]].append((row["timestamp"] or 0, row["content"]))
    return {row["id"] for row in rows if row["timestamp"] and any(
        abs(when - row["timestamp"]) < 0.01 and text != row["content"] for when, text in chats[row["session_id"]])}


def read_hermes(source):
    for path in sorted(source.home.glob(".hermes*/state.db")) + sorted(source.home.glob(".hermes*/profiles/*/state.db")):
        with source.database(path) as db:
            have, own = columns_of(db, "messages"), columns_of(db, "sessions")
            pick = lambda names, known: ", ".join(n if n in known else "NULL AS " + n for n in names)
            sessions = {row["id"]: row for row in db.execute("SELECT %s FROM sessions" % pick(
                ("id", "source", "created_source", "parent_session_id", "cwd", "model", "title"), own))}
            rows = db.execute("SELECT %s FROM messages WHERE role = 'user' ORDER BY id" % pick(
                ("id", "session_id", "content", "timestamp", "active", "compacted", "display_kind", "message_uid"),
                have)).fetchall()
        yield from hermes_records(source, path, sessions, rows)


def hermes_records(source, path, sessions, rows):
    kept, places, paragraphs = {}, collections.defaultdict(list), collections.defaultdict(set)
    rewritten, sent = hermes_copies(rows), collections.Counter(row["session_id"] for row in rows)
    for row in rows:
        text, session = row["content"] or "", sessions.get(row["session_id"])
        if session is None:
            source.problems["hermes: messages without a session"] += 1
            continue
        if text.startswith("\x00json:") or text.startswith('[{"type"'):
            with contextlib.suppress(ValueError):
                text = codex_text(json.loads(text.removeprefix("\x00json:")))
        # Compaction writes earlier prompts again in the same chat, at times under a new id.
        key = row["message_uid"] or "%s:%s" % (row["session_id"], row["id"])
        words, files = hermes_split(text)
        same, when = words_of(words or text), row["timestamp"] or 0
        copies = [k for at, k in places[row["session_id"], same] if abs(at - when) < 5 or row["id"] in rewritten]
        # It also joins several prompts into one, under the time of the first.
        parts = {words_of(p) for p in re.split(r"\n\s*\n", words) if p.strip()}
        if not copies and len(parts) > 1 and parts <= paragraphs[row["session_id"]]:
            copies = [k for (chat, _), seen in places.items() if chat == row["session_id"]
                      for at, k in seen if abs(at - when) < 0.01]
        key = copies[0] if copies else key
        live = row["active"] in (None, 1) or row["compacted"] == 1
        if key in kept:
            kept[key]["conversation"]["onThread"] |= live
            source.problems["hermes: repeated rows"] += 1
            continue
        places[row["session_id"], same].append((when, key))
        paragraphs[row["session_id"]] |= parts
        origin = session["created_source"] or session["source"]
        if session["parent_session_id"] or session["source"] == "subagent":
            author = kind("subagent", "written for a subagent")
        elif HERMES_MACHINE.match(text) or row["display_kind"]:
            author = kind("notification", "text Hermes wrote itself")
        elif session["source"] in ("oneshot", "cron", "api_server", "acp", "tool"):
            author = kind("script", "sent by a program")
        elif session["source"] == "cli" and sent[row["session_id"]] == 1:
            author = kind("script", "one-line test sent through the command line")
        else:
            author = HIS
        kept[key] = source.record(
            "hermes", key, words, from_ms(row["timestamp"] * 1000) if row["timestamp"] else None, author, path, text,
            conversation=row["session_id"], title=session["title"], project=session["cwd"], on_thread=live,
            attachments=files, model=session["model"], basis="chat", surface=origin)
    return list(kept.values())


# --- Gemini CLI ----------------------------------------------------------------------------------

def gemini_author(words):
    if words.lstrip().startswith("[Function Response:"):
        return kind("notification", "file contents a tool returned")
    return HIS


def read_gemini_cli(source):
    # The tool names each folder after the hash of the project's path.
    near = [source.home, *(p for pattern in ("*", "*/*") for p in source.home.glob(pattern))] \
        if (source.home / ".gemini" / "tmp").is_dir() else []
    projects = {hashlib.sha256(str(p).encode("utf-8", "replace")).hexdigest(): str(p) for p in near}
    for folder in sorted((source.home / ".gemini" / "tmp").glob("*")):
        chats = collections.defaultdict(list)   # chat -> [(words, time, model of the reply, raw, file)]
        for path in sorted((folder / "chats").glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            waiting = []
            for message in data.get("messages") or []:
                if message.get("type") == "user":
                    content = message.get("content")
                    text = content if isinstance(content, str) else codex_text(
                        [{"type": "text", **p} for p in content or [] if isinstance(p, dict)])
                    waiting.append([text, from_iso(message["timestamp"]), None, json.dumps(message), path])
                    chats[data.get("sessionId")].append(waiting[-1])
                elif message.get("model"):
                    for item in waiting:
                        item[2] = message["model"]
                    waiting = []
        logs = folder / "logs.json"
        rows = json.loads(logs.read_text(encoding="utf-8")) if logs.is_file() else []
        for row in rows:
            if row.get("type") != "user":
                continue
            when, chat = from_iso(row["timestamp"]), row.get("sessionId")
            same = [c for c in chats[chat] if abs((c[1] - when).total_seconds()) < 5
                    or words_of(c[0]) == words_of(row["message"])]
            same = min(same, key=lambda c: abs((c[1] - when).total_seconds()), default=None)
            if same:
                chats[chat].remove(same)
            yield source.record("gemini-cli", "%s:%s" % (chat, iso(when)), row["message"], when,
                                gemini_author(row["message"]), logs, json.dumps(row), conversation=chat,
                                project=projects.get(folder.name), model=same and same[2], basis="reply", surface="cli")
        for chat, left in chats.items():
            for text, when, model, raw, path in left:
                yield source.record("gemini-cli", "%s:%s" % (chat, iso(when)), text, when, gemini_author(text),
                                    path, raw, conversation=chat, project=projects.get(folder.name),
                                    model=model, basis="reply", surface="cli")


# --- Claude Cowork -------------------------------------------------------------------------------

UPLOADED = re.compile(r"\s*<uploaded_files>(.*?)</uploaded_files>\s*", re.S)


def close(one, other):
    """Whether two messages of one chat came in the same second."""
    times = [r["timestamp"]["utc"] for r in (one, other)]
    return one["conversation"]["id"] == other["conversation"]["id"] and all(times) and abs(
        (from_iso(times[0]) - from_iso(times[1])).total_seconds()) < 1


def read_cowork(source):
    """Cowork keeps Claude Code's own transcripts, in a hidden folder for each session."""
    root = appdata_dir(source.home) / "Claude" / "local-agent-mode-sessions"
    paths = [p for p in sorted(root.rglob("*.jsonl")) if ".claude" in p.parts and "projects" in p.parts]
    if not paths:
        return
    titles = claude_code.titles_in(root)
    written, queue = claude_code.read_written(paths, source.problems), claude_code.Queue()
    records = [r for path in paths for r in claude_code.records_of(
        path, path.relative_to(source.home).as_posix(), source.machine, written, titles, source.problems, queue)]
    records += claude_code.lost_records(queue, source.machine, written, titles)
    records = claude_code.without_repeats(records)
    for record in records:
        if record["timestamp"]["basis"] == "queue" and "never delivered" in record["author"]["reason"] and any(
                other is not record and close(other, record) for other in records):
            continue   # the app sent this command under its longer name
        record["harness"].update(name="claude-cowork", surface="desktop")
        files = UPLOADED.match(record["prompt"]["text"])
        if files and record["author"]["kind"] == "unknown":
            words = record["prompt"]["text"][files.end():].strip()
            names = re.findall(r"<file_path>(.*?)</file_path>", files.group(1), re.S)
            record["prompt"] = {"text": words, "refs": refs_of(words)}
            record["attachments"] += [attachment(last_part(n.strip())) for n in names]
            record["author"] = HIS if words else record["author"]
        yield record


TOOLS = {"codex": read_codex, "opencode": read_opencode, "antigravity": read_antigravity,
         "hermes": read_hermes, "gemini-cli": read_gemini_cli, "claude-cowork": read_cowork}


def collect(homes, machine, tools, problems):
    """One record for each prompt; an earlier home wins over a later one."""
    kept, added = {}, {}
    for number, home in enumerate(homes):
        source = Source(home, machine, problems if number == 0 else collections.Counter())
        for tool in tools:
            new = 0
            for record in TOOLS[tool](source):
                if record["id"] not in kept:
                    kept[record["id"]] = record
                    new += record["author"]["kind"] == "me"
            added.setdefault(tool, []).append(new)
    return list(kept.values()), added


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--machine", required=True, help="short name, e.g. laptop")
    parser.add_argument("--home", action="append", help="a home folder, or a snapshot's `files` folder (repeatable)")
    parser.add_argument("--tool", action="append", choices=sorted(TOOLS), help="only this tool (repeatable)")
    parser.add_argument("--db", required=True, help="prompt database; not in the repo")
    parser.add_argument("--export", help="also write only his prompts here, as .jsonl.gz")
    parser.add_argument("--sample", help="also write 50 random prompts here, to skim")
    args = parser.parse_args(argv)
    db, problems = store.open_store(args.db), collections.Counter()
    records, added = collect(args.home or [Path.home()], args.machine, args.tool or list(TOOLS), problems)
    saved = store.save(db, records)
    his = [r for r in records if r["author"]["kind"] == "me"]
    if args.sample:
        write_sample(args.sample, his, harness="the smaller tools")
    if args.export:
        path = store.refuse_repo(args.export)
        path.touch(mode=0o600)
        with gzip.open(path, "wt", encoding="utf-8") as fh:
            for record in his:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    count = lambda values: dict(sorted(collections.Counter(values).items()))
    tools = {}
    for tool in sorted({r["harness"]["name"] for r in records}):
        mine = [r for r in his if r["harness"]["name"] == tool]
        tools[tool] = {
            "his": len(mine), "hisPerHome": added[tool],
            "authors": count("%(kind)s: %(reason)s" % r["author"] for r in records if r["harness"]["name"] == tool),
            "surfaces": count(str(r["harness"]["surface"]) for r in mine),
            "projects": count(str(r["conversation"]["project"]) for r in mine),
            "models": count(str(r["model"]["name"]) for r in mine),
            "months": count(month_of(r["timestamp"]) for r in mine),
            "offThread": sum(1 for r in mine if r["conversation"].get("onThread") is False),
            "untitled": sum(1 for r in mine if not r["conversation"]["title"]),
            "withAttachments": sum(1 for r in mine if r["attachments"]),
            "withBackground": sum(1 for r in mine if r["background"]),
            "startWithTagOrBracket": sum(1 for r in mine if r["prompt"]["text"][:1] in "<[")}
    print(json.dumps({"records": len(records), "his": len(his), "saved": saved, "problems": dict(problems),
                      "tools": tools}, indent=1))


if __name__ == "__main__":
    main()
