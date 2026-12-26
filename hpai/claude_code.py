"""Import the prompts a person typed in Claude Code into the local prompt database.

    python3 -m hpai.claude_code --machine <name> --db <file> \\
        [--root <projects folder>]... [--index <claude-code-sessions folder>] \\
        [--export <file.jsonl.gz>] [--sample <file>]

Run it on the computer that holds the transcripts. They are only read. Without --root it reads
~/.claude/projects. With several roots the first one wins, and later ones (older snapshots) add
only the prompts that earlier ones lack. The report has counts only, never prompt text.

Most "user" messages in these files are not his. Claude Code's own `human` label is not enough:
older versions gave it to messages between sessions and to scheduled runs. `author_of` decides.
"""

import argparse
import base64
import collections
import datetime
import gzip
import hashlib
import html
import json
import re
import uuid
from pathlib import Path

from hpai import store
from hpai.cursor import last_part, month_of, words_of
from hpai.common import NAMESPACE, refs_of, write_sample
from hpai.common import split_background

HARNESS = "claude-code"
HOME_ROOT = Path.home() / ".claude" / "projects"

# How a message starts when Claude Code, the desktop app or another session wrote it.
MACHINE_STARTS = (
    ("<scheduled-task", "scheduled", "scheduled run"),
    ("<cross-session-message", "other-session", "message from another session"),
    ("<teammate-message", "other-session", "message from another session"),
    ("<relay", "other-session", "message relayed by another session"),
    ("<coordinator-relay", "other-session", "message relayed by another session"),
    ("Background (from the session that started this one)", "other-session", "first prompt written by another session"),
    ("<wake", "notification", "project notice without his words"),
    ("<side-sessions-event", "notification", "note about another session"),
    ("<task-notification", "notification", "task notice"),
    ("<local-command-", "notification", "output of a slash command"),
    ("<bash-stdout", "notification", "output of a shell command"),
    ("<bash-stderr", "notification", "output of a shell command"),
    ("[Request interrupted by user", "notification", "note that he pressed stop"),
    ("[MESSAGE FROM NON-USER SOURCE", "notification", "note written by the desktop app"),
    ("[SYSTEM NOTIFICATION", "notification", "task notice"),
    ("[Cross-session idle notice", "notification", "note about another session"),
    ("The app was quit while you w", "notification", "note written by the desktop app"),
    ("This session is being continued from a previous co", "notification", "summary of the chat so far"),
)
# Blocks the app adds around his words.
ADDED = re.compile(r"<(system-reminder|system-note|artifact-view-context)(?:\s[^>]*)?>.*?</\1>", re.S)
# The app can join his prompt with a message from another session that waited beside it.
JOINED = re.compile(r"<(cross-session-message|task-notification)\b[^>]*>.*?</\1>", re.S)
PROJECT_FILE = re.compile(r"\s*<attachment\b([^>]*)>\s*</attachment>")
APP_ANSWER = re.compile(r"\[User (?:did not answer|dismissed)[^\]]*\]")
PASTED = re.compile(r'<pasted_content(?: id="([^"]*)")?>\n?(.*?)\n?</pasted_content(?: id="\1")?>', re.S)
TAG = re.compile(r"<([a-z]+(?:[-_][a-z]+)+)[\s>]")
FILES_FIRST = re.compile(r'(?:\s*@"[^"\n]*")+\s*(?=<wake)')   # attached files, ahead of a project notice
PROJECT_MESSAGE = re.compile(r"<message\b([^>]*)>(.*?)</message>", re.S)
REFUSED = re.compile(r"\bthe user said:\n(.*)", re.S)
REFUSED_NOTE = re.compile(r"\n\nNote: The user's next message may contain a correction.*", re.S)
# The desktop app's buttons send these as if he had typed them.
BUTTON = re.compile(r"Commit the working tree changes with a sensible message\.|Merge the branch into main\.|Try again"
                    r"|Do this task here: “[^”]*”|Cancel the recurring loop with job ID `\w+` by calling CronDelete.*")
# Tool inputs in which Claude writes a message or a first prompt for another session.
WRITTEN_FOR_OTHERS = ("prompt", "message", "initial_prompt", "initialPrompt", "instructions")


def text_of(content):
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text") or "" for b in content or []
                     if isinstance(b, dict) and b.get("type") == "text")


def tag_text(text, name):
    found = re.search(r"<%s>(.*?)</%s>" % (name, name), text, re.S)
    return found.group(1).strip() if found else ""


def split_text(text):
    """(his words, pasted parts), without the blocks that the app added."""
    text = ADDED.sub("", text)
    start = text.lstrip()
    if start.startswith(("<command-name>", "<command-message>")):
        words = "%s %s" % (tag_text(text, "command-name"), tag_text(text, "command-args"))
        return words.strip(), []
    if start.startswith("<bash-input>"):
        return "!" + tag_text(text, "bash-input"), []
    if not start.startswith("<"):
        text = JOINED.sub("", text)
    background = [{"text": p, "basis": "marked"} for _, p in PASTED.findall(text) if p.strip()]
    words, headed = split_background(PASTED.sub("", text).strip())
    return words, background + ([{"text": headed, "basis": "his headings"}] if headed else [])


def attachments_of(content):
    found = []
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict) or block.get("type") not in ("image", "document"):
            continue
        source = block.get("source") or {}
        data = source.get("data") if source.get("type") == "base64" else None
        raw = base64.b64decode(data) if data else None
        found.append({"name": block.get("title"), "mime": source.get("media_type"),
                      "bytes": len(raw) if raw else None,
                      "sha256": hashlib.sha256(raw).hexdigest() if raw else None, "stored": False})
    return found


def no_bytes(name):
    return {"name": name, "mime": None, "bytes": None, "sha256": None, "stored": False}


def his_project_message(text):
    """(message id, time, words, files) of the message he wrote in a Claude project, or None."""
    for attributes, body in PROJECT_MESSAGE.findall(text):
        has = dict(re.findall(r'([\w-]+)="([^"]*)"', attributes))
        if (has.get("trigger"), has.get("from"), has.get("trust")) == ("true", "human", "principal"):
            files = [no_bytes(dict(re.findall(r'([\w-]+)="([^"]*)"', f)).get("name"))
                     for f in PROJECT_FILE.findall(body)]
            return has.get("id"), has.get("sent-at"), html.unescape(PROJECT_FILE.sub("", body)).strip(), files
    return None


class Written:
    """What Claude wrote for other sessions, to spot it when it comes back as a "user" message."""

    def __init__(self):
        self.starts = collections.defaultdict(list)   # first words -> [(time, all words)]

    def add(self, when, value):
        words = words_of(value)
        if len(words) >= 40:
            self.starts[words[:40]].append((when, words))

    def has(self, when, text):
        words = words_of(text)
        return any(earlier <= when and words.startswith(whole)
                   for earlier, whole in self.starts.get(words[:40], ()))


def author_of(entry, text, words, written, subagent=False):
    """`text` is the raw message and `words` is what is left of it for him."""
    kind = lambda name, reason: {"kind": name, "reason": reason}
    origin = (entry.get("origin") or {}).get("kind")
    if subagent or entry.get("isSidechain") or entry.get("agentId"):
        return kind("subagent", "written for or inside a subagent")
    if entry.get("isCompactSummary"):
        return kind("notification", "summary of the chat so far")
    start = ADDED.sub("", text).lstrip()
    for opening, name, reason in MACHINE_STARTS:
        if start.startswith(opening):
            return kind(name, reason)
    if origin in ("peer", "coordinator"):
        return kind("other-session", "message from another session")
    if origin not in (None, "human"):
        return kind("notification", "origin: %s" % origin)
    if entry.get("isMeta"):
        return kind("notification", "text the app added")
    if (entry.get("entrypoint") or "").startswith("sdk"):
        return kind("script", "sent by a program")
    if re.match(r"/model(\s|$)", words) and start.startswith("<command"):
        return kind("notification", "the app's model picker")
    if BUTTON.fullmatch(words):
        return kind("notification", "text of an app button")
    if not words:
        return kind("unknown", "no words, only attachments or pasted text")
    if written.has(entry.get("timestamp") or "", words):
        return kind("other-session", "Claude wrote it in a tool call")
    if entry.get("textNotTyped") or entry.get("hostSaysNotTyped"):
        return kind("unknown", "the app says it was not typed")
    odd = TAG.match(words)
    if odd:
        return kind("unknown", "starts with <%s>" % odd.group(1))
    return kind("me", "typed in Claude Code; no sign of a machine")


def offered_in(message):
    """The replies Claude suggests at the end of a turn. A click sends one as if he had typed it."""
    for block in message.get("content") or []:
        if isinstance(block, dict) and block.get("type") == "tool_use" and (
                block.get("name") or "").endswith("wrap_up"):
            actions = (block.get("input") or {}).get("actions")
            for action in actions if isinstance(actions, list) else []:
                if isinstance(action, dict):
                    yield from (words_of(value) for value in action.values() if isinstance(value, str))


def answers_of(result):
    """[(question, his words)] typed as an answer to Claude's questions. Chosen options are not his words."""
    found = []
    if not isinstance(result, dict) or not isinstance(result.get("answers"), dict):
        return found
    for question in result.get("questions") or []:
        asked = question.get("question")
        answer = result["answers"].get(asked)
        rest = ", ".join(answer) if isinstance(answer, list) else answer or ""
        for label in sorted((o.get("label") or "" for o in question.get("options") or []),
                            key=len, reverse=True):
            if label:
                rest = re.sub(r"(^|, )%s(?=, |$)" % re.escape(label), "", rest)
        notes = ((result.get("annotations") or {}).get(asked) or {}).get("notes") or ""
        his = "\n".join(part.strip(", ") for part in (rest, notes) if part.strip(", "))
        if his and not APP_ANSWER.fullmatch(his):
            found.append((asked, his))
    return found


def refusal_of(block):
    """What he typed when he turned down a tool call or a plan, or None."""
    text = text_of(block.get("content"))
    if not text.startswith("The user doesn't want to proceed with this tool use"):
        return None
    found = REFUSED.search(text)
    return REFUSED_NOTE.sub("", found.group(1)).strip() or None if found else None


def titles_in(folder):
    titles = {}
    for path in sorted(Path(folder).rglob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("cliSessionId") and data.get("title"):
            titles[data["cliSessionId"]] = data["title"]
    return titles


def project_of(cwd):
    return last_part(re.split(r"[/\\]\.claude[/\\]worktrees[/\\]", cwd)[0]) if cwd else None


def entries_of(path, problems):
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.strip():
                try:
                    entry = json.loads(line)
                except ValueError:
                    problems["unreadable lines"] += 1
                    continue
                if isinstance(entry, dict):
                    yield line.rstrip("\n"), entry


def read_written(paths, problems):
    written = Written()
    for path in paths:
        for _, entry in entries_of(path, problems):
            if entry.get("type") != "assistant":
                continue
            for block in (entry.get("message") or {}).get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    for name in WRITTEN_FOR_OTHERS:
                        value = (block.get("input") or {}).get(name)
                        if isinstance(value, str):
                            written.add(entry.get("timestamp") or "", value)
    return written


class Queue:
    """Texts that waited in a queue, and the words of every message, over all the transcripts."""

    def __init__(self):
        self.waited = {}      # (session, time) -> (raw line, entry, transcript, title)
        self.messages = set()

    def lost(self):
        """Those that never became a message, such as mistyped commands or prompts cut off by a crash."""
        return [w for w in self.waited.values() if words_of(text_of(w[1].get("content"))) not in self.messages]


def lost_records(queue, machine, written, titles):
    records = []
    for raw, entry, file, name in queue.lost():
        text = text_of(entry.get("content"))
        words, background = split_text(text)
        author = author_of(entry, text, words, written)
        if author["kind"] != "me":
            continue
        chat, when = entry.get("sessionId") or Path(file).stem, entry.get("timestamp")
        key = "%s:queue:%s:%s" % (HARNESS, chat, when)
        record = new_record(key, entry, raw, when, words, {
            "kind": "me", "reason": "waited in the queue and was never delivered"},
            machine, file, background, basis="queue")
        record["conversation"].update(id=chat, title=titles.get(chat) or name)
        records.append(record)
    return records


def new_record(key, entry, raw, when, words, author, machine, file,
               background=(), attachments=(), basis="prompt"):
    return {
        "id": str(uuid.uuid5(NAMESPACE, key)),
        "prompt": {"text": words, "refs": refs_of(words)},
        "background": list(background), "attachments": list(attachments),
        "timestamp": {"utc": when, "precision": "ms" if when else "unknown", "basis": basis},
        "harness": {"name": HARNESS, "surface": (entry.get("entrypoint") or "").replace(
            "claude-", "") or None, "version": entry.get("version")},
        "model": {"name": None, "basis": None}, "author": author,
        "conversation": {"id": entry.get("sessionId") or Path(file).stem, "title": None,
                         "project": project_of(entry.get("cwd"))},
        "seenIn": [{"machine": machine, "file": file, "locator": key.split(":", 1)[1],
                    "sha256": hashlib.sha256(raw.encode()).hexdigest()}],
    }


def records_of(path, file, machine, written, titles, problems, queue):
    """A record for each "user" message in one transcript, his or not, tool results aside."""
    subagent = "subagents" in Path(path).parts
    records, waiting, queued, names, lost, offered = [], [], collections.defaultdict(list), {}, [], set()

    def add(key, entry, raw, when, words, author, *more, **others):
        records.append(new_record(key, entry, raw, when, words, author, machine, file, *more, **others))
        waiting.append(records[-1])

    def add_message(own_id, entry, raw, content):
        text, when, basis = text_of(content), entry.get("timestamp"), "prompt"
        queue.messages.add(words_of(text))
        files = FILES_FIRST.match(text)
        named = [no_bytes(last_part(p)) for p in re.findall(r'@"([^"]+)"', files.group(0))] if files else []
        text = FILES_FIRST.sub("", text)
        project = his_project_message(text) if text.lstrip().startswith("<wake") else None
        if project and not (subagent or entry.get("isMeta")):
            message, sent, words, listed = project
            if words:
                add("claude-project:%s" % (message or own_id), entry, raw, normal(sent) or when, words,
                    {"kind": "me", "reason": "his message in a Claude project"},
                    attachments=listed or named, basis="project message")
                return
        words, background = split_text(text)
        queue.messages.add(words_of(words))   # a command is queued as he typed it
        # A prompt sent while Claude was busy waits in a queue; the time he sent it is there.
        earlier = [t for t in queued.get(words_of(text), ()) if when and t <= when]
        if earlier:
            when, basis = max(earlier), "queue"
            queued[words_of(text)].remove(when)   # each wait belongs to one message
        author = author_of(entry, text, words, written, subagent)
        if author["kind"] == "me" and words_of(words) in offered:
            author = {"kind": "notification", "reason": "a suggested reply he picked"}
        add("%s:%s" % (HARNESS, own_id), entry, raw, when, words, author,
            background, attachments_of(content), basis)

    for raw, entry in entries_of(path, problems):
        kind = entry.get("type")
        if kind in ("custom-title", "ai-title"):
            names[kind] = entry.get("customTitle") or entry.get("aiTitle") or names.get(kind)
        elif kind == "assistant":
            offered.update(offered_in(entry.get("message") or {}))
            model = (entry.get("message") or {}).get("model")
            if model and model != "<synthetic>":
                for record in waiting:
                    record["model"] = {"name": model, "basis": "reply"}
                waiting = []
        elif kind == "queue-operation" and entry.get("operation") == "enqueue":
            queued[words_of(text_of(entry.get("content")))].append(entry.get("timestamp") or "")
            if not subagent:
                lost.append((raw, entry))
        elif kind == "attachment":
            sent = entry.get("attachment") or {}
            if sent.get("type") == "queued_command" and sent.get("commandMode", "prompt") == "prompt":
                add_message(sent.get("source_uuid") or entry["uuid"], {
                    **entry, "origin": sent.get("origin"), "isMeta": sent.get("isMeta"),
                    "timestamp": sent.get("timestamp") or entry.get("timestamp")}, raw, sent.get("prompt"))
        elif kind == "user" and entry.get("uuid"):
            content = (entry.get("message") or {}).get("content")
            blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
            results = [b for b in blocks if b.get("type") == "tool_result"]
            if not results:
                add_message(entry["uuid"], entry, raw, content)
                continue
            if subagent or entry.get("isSidechain"):
                continue
            for asked, his in answers_of(entry.get("toolUseResult")):
                add("%s:%s:answer:%s" % (HARNESS, entry["uuid"], asked), entry, raw,
                    entry.get("timestamp"), his,
                    {"kind": "me", "reason": "typed as the answer to a question"},
                    [{"text": asked, "basis": "question"}])
            for block in results:
                his = refusal_of(block)
                if his:
                    add("%s:%s:refusal" % (HARNESS, entry["uuid"]), entry, raw, entry.get("timestamp"),
                        his, {"kind": "me", "reason": "typed when turning down a tool call"})
    for record in records:
        conversation = record["conversation"]
        conversation["title"] = (titles.get(conversation["id"]) or names.get("custom-title")
                                 or names.get("ai-title"))
        # A program that runs `claude` from a desktop session passes for the app, but the app never lists its chat.
        if (titles and not conversation["title"] and record["author"]["kind"] == "me"
                and record["harness"]["surface"] == "desktop"):
            record["author"] = {"kind": "script", "reason": "the app never listed this chat"}
    # The queue entries of a program's chat are not his either.
    for raw, entry in lost if not records or any(r["author"]["kind"] == "me" for r in records) else []:
        if text_of(entry.get("content")).strip():
            queue.waited.setdefault((entry.get("sessionId"), entry.get("timestamp")), (
                raw, entry, file, names.get("custom-title") or names.get("ai-title")))
    return records


def normal(stamp):
    """An ISO time as UTC with milliseconds, or None."""
    if not stamp:
        return None
    when = datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    return when.astimezone(datetime.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def without_repeats(records):
    """One record for each id. Transcripts copy earlier messages when a session is moved or forked."""
    kept = {}
    for record in records:
        old = kept.setdefault(record["id"], record)
        old["seenIn"] += [seen for seen in record["seenIn"] if seen not in old["seenIn"]]
    return list(kept.values())


def collect(roots, machine, titles, problems):
    """(records, counts per root). An earlier root wins over a later one."""
    records, known, added = [], set(), {}
    for number, root in enumerate(roots):
        root = Path(root)
        paths = sorted(root.rglob("*.jsonl"))
        written, queue = read_written(paths, problems), Queue()
        found = [record for path in paths for record in records_of(
            path, path.relative_to(root).as_posix(), machine, written, titles, problems, queue)]
        found += lost_records(queue, machine, written, titles)
        new = [r for r in without_repeats(found) if r["id"] not in known]
        known.update(r["id"] for r in new)
        records += new
        added["root %d" % (number + 1)] = {"files": len(paths), "records": len(new), "his": sum(
            1 for r in new if r["author"]["kind"] == "me")}
    return records, added


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--machine", required=True, help="short name, e.g. laptop")
    parser.add_argument("--root", action="append", help="a projects folder (repeatable; the first one wins)")
    parser.add_argument("--index", help="the desktop app's claude-code-sessions folder, for titles")
    parser.add_argument("--db", required=True, help="prompt database; not in the repo")
    parser.add_argument("--export", help="also write only his prompts here, as .jsonl.gz")
    parser.add_argument("--sample", help="also write 50 random prompts here, to skim")
    args = parser.parse_args(argv)
    db = store.open_store(args.db)
    problems = collections.Counter()
    titles = titles_in(args.index) if args.index else {}
    records, added = collect(args.root or [HOME_ROOT], args.machine, titles, problems)
    saved = store.save(db, records)
    his = [r for r in records if r["author"]["kind"] == "me"]
    if args.sample:
        write_sample(args.sample, his, harness=HARNESS)
    if args.export:
        path = store.refuse_repo(args.export)
        path.touch(mode=0o600)
        with gzip.open(path, "wt", encoding="utf-8") as fh:
            for record in his:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    count = lambda values: dict(sorted(collections.Counter(values).items()))
    print(json.dumps({
        "roots": added, "records": len(records), "saved": saved,
        "authors": count("%(kind)s: %(reason)s" % r["author"] for r in records),
        "his": len(his), "problems": dict(problems),
        "hisSurfaces": count(str(r["harness"]["surface"]) for r in his),
        "hisTimes": count(r["timestamp"]["basis"] for r in his),
        "hisModels": count(str(r["model"]["name"]) for r in his),
        "hisProjects": count(str(r["conversation"]["project"]) for r in his),
        "hisUntitled": sum(1 for r in his if not r["conversation"]["title"]),
        "withAttachments": sum(1 for r in his if r["attachments"]),
        "withPastes": sum(1 for r in his if r["background"]),
        "commands": count(r["prompt"]["text"].split()[0] for r in his
                          if re.match(r"/[a-z][\w:-]*(\s|$)", r["prompt"]["text"])),
        "months": count(month_of(r["timestamp"]) for r in his),
    }, indent=1))


if __name__ == "__main__":
    main()
