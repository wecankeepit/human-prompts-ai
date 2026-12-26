"""Import the prompts in Cursor's own databases into the local prompt database.

    python3 -m hpai.cursor --machine <name> --state <state.vscdb> --db <file> \\
        [--state <another>] [--workspaces <workspaceStorage folder>] \\
        [--log <cursor_prompts_log.jsonl>] [--sample <file>]

Run it on the computer that holds the databases. They are opened read-only and as unchanging
files, so nothing is written beside them: give it snapshots or archives, not a database that
Cursor has open. Saved logins and Cursor's encryption keys are never read.
The report has counts only, never prompt text.

Cursor's `createdAt` is missing from old bubbles, and in 2026 it rewrote many others in bulk.
`sure_time` and `times_by_words` show what is used instead. A prompt that nothing dates gets the span it lies in.
"""

import argparse
import collections
import datetime
import hashlib
import json
import re
import sqlite3
import uuid
from pathlib import Path
from urllib.parse import unquote

from hpai import store
from hpai.common import NAMESPACE, refs_of, write_sample

HARNESS = "cursor"
UTC = datetime.timezone.utc
PERSON = 1  # a bubble's `type`; replies are 2

# Cursor's buttons send these as if he had typed them.
BUTTONS = (
    "Implement the plan as specified, it is attached for your reference. Do NOT edit the plan file itself.",
    "Execute the selected diff-tab commit action.",
    "Execute the selected diff-tab commit-and-push action.",
)
NOTICE = re.compile(r"\s*(?:<timestamp>[^<]*</timestamp>\s*)?<system_notification>")


def open_unchanging(path):
    wal = Path(str(path) + "-wal")
    if wal.exists() and wal.stat().st_size:
        raise SystemExit("%s has writes waiting beside it. Use a snapshot of it." % path)
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro&immutable=1", uri=True)


class State:
    """What one global database holds: chats, his bubbles, when replies began, and dated copies."""

    def __init__(self):
        self.chats = {}
        self.bubbles = []                               # (chat, bubble id, raw row, bubble)
        self.replies = collections.defaultdict(dict)    # chat -> reply's bubble id -> time
        self.dated = collections.defaultdict(set)       # words -> times, from what the model was sent
        self.unread_dates = 0


def read_state(path):
    state, db = State(), open_unchanging(path)
    db.text_factory = lambda raw: raw.decode("utf-8", "replace")
    # NOT INDEXED reads the file front to back once. Following the index would jump around it,
    # which takes hours for a large file on a spinning drive.
    rows = db.execute(
        "SELECT key, CAST(value AS TEXT) FROM cursorDiskKV NOT INDEXED WHERE value IS NOT NULL "
        "AND ((key >= 'composerData:' AND key < 'composerData;') "
        "OR (key >= 'bubbleId:' AND key < 'bubbleId;') "
        "OR (key >= 'agentKv:blob:' AND key < 'agentKv:blob;' AND instr(value, '<timestamp>')))")
    for key, value in rows:
        kind, chat, *rest = key.split(":")
        if kind == "agentKv":
            read_sent_message(state, value)
            continue
        data = json.loads(value)
        if not data:
            continue
        if kind == "composerData":
            state.chats[chat] = data
        elif data.get("type") == PERSON:
            state.bubbles.append((chat, rest[0], value, data))
        else:
            # clientStartTime counts from an unknown start; this one is a real clock time.
            began = (data.get("timingInfo") or {}).get("clientRpcSendTime")
            if began and began > 1e12:
                state.replies[chat][rest[0]] = from_ms(began)
    db.close()
    return state


SENT_AT = re.compile(r"(\w{3})\w* (\d{1,2}), (\d{4}),? (\d{1,2}:\d{2})\s([AP]M) "
                     r"\(UTC([+-]\d{1,2})(?::?(\d{2}))?\)")
SENT = re.compile(r"<timestamp>([^<]*)</timestamp>.*?<user_query>\n?(.*?)\n?</user_query>", re.S)


def read_sent_message(state, value):
    """Later versions of Cursor tell the model the time, to the minute, with each prompt."""
    try:
        data = json.loads(value)
    except ValueError:
        return
    if not isinstance(data, dict) or data.get("role") != "user":
        return
    content = data.get("content")
    if isinstance(content, list):
        content = "\n".join(c.get("text") or "" for c in content if isinstance(c, dict))
    for stamp, text in SENT.findall(content or ""):
        found = SENT_AT.search(stamp)
        if not found:
            state.unread_dates += 1
            continue
        month, day, year, clock, half, hours, minutes = found.groups()
        local = datetime.datetime.strptime(" ".join((month, day, year, clock, half)), "%b %d %Y %I:%M %p")
        offset = datetime.timedelta(hours=abs(int(hours)), minutes=int(minutes or 0))
        zone = datetime.timezone(-offset if hours.startswith("-") else offset)
        state.dated[words_of(text)].add(local.replace(tzinfo=zone).astimezone(UTC))


def words_of(text):
    return " ".join(text.split())


def from_iso(text):
    return datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)


def from_ms(number):
    return datetime.datetime.fromtimestamp(number / 1000, UTC) if number else None


def iso(when):
    return when.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (when.microsecond // 1000)


def stamped_in_bulk(times):
    """Which of one chat's times Cursor wrote all at once: 3 or more, each within a second of the next."""
    order = sorted(range(len(times)), key=lambda i: times[i])
    bulk, run = set(), []
    for i in order:
        if run and (times[i] - times[run[-1]]).total_seconds() > 1:
            run = []
        run.append(i)
        if len(run) >= 3:
            bulk.update(run)
    return bulk


def rich_text(value):
    """The words of Cursor's rich text box, which a few bubbles have in place of plain text."""
    try:
        node = json.loads(value)
    except (TypeError, ValueError):
        return value if isinstance(value, str) else ""

    def walk(node):
        if isinstance(node, list):
            return "".join(walk(n) for n in node)
        if not isinstance(node, dict):
            return ""
        if node.get("type") in ("linebreak", "hardBreak"):
            return "\n"
        inside = node.get("text") or walk(node.get("children") or node.get("content")
                                          or node.get("root") or [])
        return inside + ("\n" if node.get("type") == "paragraph" else "")
    return walk(node).strip()


def text_of(bubble):
    return bubble.get("text") or rich_text(bubble.get("richText"))


def author_of(text, bubble, chat):
    if bubble.get("isSimulatedMsg") or NOTICE.match(text):
        return {"kind": "notification", "reason": "message Cursor wrote itself"}
    if chat.get("subagentInfo") or bubble.get("subagentSpawnTaskToolCallId"):
        return {"kind": "subagent", "reason": "the chat was started by another agent"}
    if text.strip().startswith(BUTTONS):
        return {"kind": "notification", "reason": "text of a Cursor button"}
    if not text.strip():
        return {"kind": "unknown", "reason": "no words, only attachments"}
    return {"kind": "me", "reason": "typed in Cursor; no sign of a machine"}


def model_of(bubble, chat):
    name = (bubble.get("modelInfo") or {}).get("modelName")
    if name:
        return {"name": name, "basis": "prompt"}
    name = (chat.get("modelConfig") or {}).get("modelName")
    # The chat keeps one model, the last one chosen, so this is a guess for a given prompt.
    return {"name": name, "basis": "chat"} if name else {"name": None, "basis": None}


def attachments_of(bubble):
    context = bubble.get("context") or {}
    images = context.get("selectedImages") or bubble.get("images") or []
    paths = [image.get("path") for image in images]
    paths += [(f.get("uri") or {}).get("path") for f in context.get("fileSelections") or []]
    return [{"name": last_part(path), "mime": None, "bytes": None,
             "sha256": None, "stored": False} for path in paths]


def background_of(bubble):
    """Code or text he attached as a selection, which Cursor keeps apart from his words."""
    parts = [s.get("text") for s in (bubble.get("context") or {}).get("selections") or []]
    parts += ["\n".join(c.get("lines") or []) for c in bubble.get("attachedCodeChunks") or []]
    return [{"text": part, "basis": "marked"} for part in dict.fromkeys(parts) if part]


class Lists:
    """Cursor's per-folder lists of recent prompts. They hold some that no bubble has."""

    def __init__(self):
        self.lists = []      # (folder id, file name, project, prompt texts in order, earliest chat)
        self.sent = {}       # generation id -> (time, words)
        self.by_words = collections.defaultdict(set)   # words -> times
        self.projects = {}   # chat -> the name of the folder it was in
        self.where = {}      # words -> (folder id, file name, locator, text)


def read_lists(folder):
    found = Lists()
    for path in sorted(Path(folder).glob("*/state.vscdb*")):
        if path.name not in ("state.vscdb", "state.vscdb.backup"):
            continue
        db = open_unchanging(path)
        get = lambda key: json.loads((db.execute(
            "SELECT CAST(value AS TEXT) FROM ItemTable WHERE key = ?", (key,)).fetchone()
            or ["null"])[0] or "null")
        prompts = [p.get("text") or "" for p in get("aiService.prompts") or []]
        chats = (get("composer.composerData") or {}).get("allComposers") or []
        for number, sent in enumerate(get("aiService.generations") or []):
            text = sent.get("textDescription") or ""
            if sent.get("type") != "composer" or not text.strip():
                continue   # `apply` entries are file names, not his words
            when = from_ms(sent["unixMs"])
            found.sent[sent["generationUUID"]] = (when, words_of(text))
            found.by_words[words_of(text)].add(when)
            found.where.setdefault(words_of(text), (
                path.parent.name, path.name, "aiService.generations %d" % number, text))
        db.close()
        workspace = path.parent / "workspace.json"
        data = json.loads(workspace.read_text(encoding="utf-8")) if workspace.exists() else {}
        project = last_part(data.get("folder"))
        if project:
            found.projects.update((c["composerId"], project) for c in chats if c.get("composerId"))
        found.lists.append((path.parent.name, path.name, project, prompts,
                            min((from_ms(c["createdAt"]) for c in chats if c.get("createdAt")),
                                default=None)))
    return found


def last_part(path):
    return unquote(re.split(r"[/\\]", path.rstrip("/\\"))[-1]) if path else None


def read_log(path):
    """An older export of the prompts, made before Cursor rewrote some of the times."""
    chats = collections.defaultdict(list)
    for line in Path(path).read_text(encoding="utf-8").split("\n"):
        if line.strip():
            row = json.loads(line)
            chats[row["conversation_id"]].append((from_iso(row["timestamp"]), words_of(row["prompt"])))
    times = collections.defaultdict(set)
    for chat, rows in chats.items():
        bulk = stamped_in_bulk([when for when, _ in rows])
        for i, (when, words) in enumerate(rows):
            if i not in bulk:
                times[chat, words].add(when)
    return times


def order_of(chat):
    return [h.get("bubbleId") for h in chat.get("fullConversationHeadersOnly") or []]


def replies_after(order, his, replies):
    """For each of his bubbles: when the first reply after it, and before his next one, began."""
    found, current = {}, None
    for bubble in order:
        if bubble in his:
            current = bubble
        elif current and bubble in replies:
            found.setdefault(current, replies[bubble])
    return found


def sure_time(bubble, bulk, reply, lists):
    """(time, precision, basis) from this very bubble, its reply or its id; None if they have none."""
    own = from_iso(bubble["createdAt"]) if bubble.get("createdAt") else None
    late = own and reply and reply < own - datetime.timedelta(minutes=1)
    if own and not bulk and not late:
        return own, "ms", "prompt"
    sent = lists.sent.get(bubble.get("requestId"))
    if sent:
        return sent[0], "ms", "prompt list"
    return (reply, "second", "start of the reply") if reply else None


def times_by_words(words, times, spans, sources):
    """Date prompts by their words. `words`, `times` and `spans(i)` describe one chat's prompts.

    Words can repeat, so a time counts only if it is the one that fits, no prompt with the same
    words has it already, and no other undated one with the same words could have it.
    """
    slack = datetime.timedelta(minutes=1)   # some sources cut off the seconds

    def fits(when, i):
        low, high = spans(i)
        return (not low or when >= low - slack) and (not high or when <= high + slack)
    changed = True
    while changed:   # each time found narrows the span of its neighbours
        changed = False
        for i, text in enumerate(words):
            if times[i] or not text:
                continue
            same = [j for j, other in enumerate(words) if j != i and other == text]
            taken = [times[j][0] for j in same if times[j]]
            for found, precision, basis in sources(text):
                fit = [t for t in found if fits(t, i) and all(abs(t - other) > slack for other in taken)]
                if len(fit) == 1 and not any(fits(fit[0], j) for j in same if not times[j]):
                    times[i], changed = (fit[0], precision, basis), True
                    break


def exact(when, precision, basis):
    return {"utc": iso(when), "precision": precision, "basis": basis}


def between(low, high):
    known = low and high and low <= high
    return {"utc": None, "precision": "range" if known else "unknown",
            "earliestUtc": iso(low) if low else None, "latestUtc": iso(high) if high else None}


CODED_PATH = re.compile(r"^(?:Users|home)-[^-]+-(?:develop|Desktop|Documents|Projects)-(?=.)")
CODE_FOLDER = re.compile(r"/(?:Users|home)/[^/]+/(?:develop|Desktop|Documents|Projects)/([^/]+)/")


def project_of(bubble, chat):
    """The name of the folder he was working in, where Cursor recorded it."""
    uri = (chat.get("workspaceIdentifier") or {}).get("uri") or {}
    path = uri.get("fsPath") or uri.get("path") if isinstance(uri, dict) else uri
    folders = bubble.get("workspaceUris") or []
    if not path and bubble.get("workspaceProjectDir"):
        # ~/.cursor/projects/<the folder's whole path, with dashes for slashes>
        return CODED_PATH.sub("", last_part(bubble["workspaceProjectDir"]))
    return last_part(path or (folders[0] if folders else None))


def project_by_files(chat):
    """The one project folder whose files the chat used, if there is only one."""
    files = json.dumps([chat.get(field) for field in (
        "originalFileStates", "newlyCreatedFiles", "allAttachedFileCodeChunksUris")], ensure_ascii=False)
    used = {unquote(name) for name in CODE_FOLDER.findall(files)}
    return used.pop() if len(used) == 1 else None


def records_of(state, lists, log, machine, file):
    """A record for each of his bubbles, dated as well as the sources allow."""
    chats = collections.defaultdict(list)
    for chat_id, bubble_id, raw, bubble in state.bubbles:
        chats[chat_id].append((bubble_id, raw, bubble))
    chats_with = collections.defaultdict(set)
    for chat_id, _, _, bubble in state.bubbles:
        chats_with[words_of(text_of(bubble))].add(chat_id)
    records = []
    for chat_id, found in chats.items():
        chat = state.chats.get(chat_id, {})
        listed, by_files = lists.projects.get(chat_id), project_by_files(chat)
        order = order_of(chat)
        place = {b: i for i, b in enumerate(order)}
        his = {bubble_id for bubble_id, _, _ in found}
        found.sort(key=lambda f: (place.get(f[0], len(order)), f[2].get("createdAt") or "", f[0]))
        stamped = [i for i, f in enumerate(found) if f[2].get("createdAt")]
        bulk = {stamped[i] for i in stamped_in_bulk(
            [from_iso(found[i][2]["createdAt"]) for i in stamped])}
        replies = replies_after(order, his, state.replies.get(chat_id, {}))
        began, changed = from_ms(chat.get("createdAt")), from_ms(chat.get("lastUpdatedAt"))
        texts = [text_of(bubble) for _, _, bubble in found]
        words = [words_of(text) for text in texts]
        times = [sure_time(bubble, i in bulk, replies.get(bubble_id), lists)
                 for i, (bubble_id, _, bubble) in enumerate(found)]

        def bounds(i):
            """The chat's own span, or less: a prompt was sent between its dated neighbours."""
            created = found[i][2].get("createdAt")
            low, high = began, from_iso(created) if created else changed
            if found[i][0] in place:
                dated = [(j, t[0]) for j, t in enumerate(times) if t and found[j][0] in place]
                low = max([t for j, t in dated if j < i] + [low] * bool(low), default=None)
                high = min([t for j, t in dated if j > i] + [high] * bool(high), default=None)
            return low, high

        def sources(text):
            yield log.get((chat_id, text), ()), "ms", "older export"
            if len(chats_with[text]) == 1:   # these two do not say which chat they are from
                yield lists.by_words.get(text, ()), "ms", "prompt list"
                yield state.dated.get(text, ()), "minute", "sent message"
        times_by_words(words, times, bounds, sources)
        kept = {}
        for i, (bubble_id, raw, bubble) in enumerate(found):
            on_thread = bubble_id in place
            text = texts[i]
            refs = refs_of(text)
            links = (bubble.get("context") or {}).get("externalLinks") or []
            refs += [{"kind": "url", "value": link["url"]} for link in links
                     if link.get("url") and link["url"] not in {r["value"] for r in refs}]
            record = {
                "id": str(uuid.uuid5(NAMESPACE, "%s:%s" % (HARNESS, bubble_id))),
                "prompt": {"text": text, "refs": refs},
                "background": background_of(bubble),
                "attachments": attachments_of(bubble),
                "timestamp": exact(*times[i]) if times[i] else between(*bounds(i)),
                "harness": {"name": HARNESS, "surface": "desktop", "version": None},
                "model": model_of(bubble, chat),
                "author": author_of(text, bubble, chat),
                "conversation": {"id": chat_id, "title": chat.get("name"),
                                 "project": listed or project_of(bubble, chat) or by_files,
                                 "onThread": on_thread},
                "seenIn": [{"machine": machine, "file": file,
                            "locator": "bubbleId:%s:%s" % (chat_id, bubble_id),
                            "sha256": hashlib.sha256(raw.encode()).hexdigest()}],
            }
            # Cursor sometimes keeps one sent prompt under two ids.
            twin = kept.get(words_of(text)) if times[i] and text.strip() else None
            if twin and abs((twin[0] - times[i][0]).total_seconds()) <= 2:
                twin[1]["seenIn"] += record["seenIn"]
                continue
            if times[i]:
                kept[words_of(text)] = times[i][0], record
            records.append(record)
    return records


def list_records(lists, records, machine):
    """The prompts that only the per-folder lists have, once for each wording."""
    times = collections.defaultdict(set)
    for record in records:
        times[words_of(record["prompt"]["text"])].add(record["timestamp"]["utc"])
    dates = {words: {from_iso(t) for t in found if t} if None not in found else set()
             for words, found in times.items()}
    new = {}

    def add(words, text, timestamp, project, folder, file, locator):
        seen = {"machine": machine, "file": "workspaceStorage/%s/%s" % (folder, file),
                "locator": locator, "sha256": hashlib.sha256(text.encode()).hexdigest()}
        if words in new:
            old = new[words]
            old["seenIn"].append(seen)
            if span(timestamp) < span(old["timestamp"]):
                old["timestamp"] = timestamp
            return
        new[words] = {
            "id": str(uuid.uuid5(NAMESPACE, "%s:words:%s" % (
                HARNESS, hashlib.sha256(words.encode()).hexdigest()))),
            "prompt": {"text": text, "refs": refs_of(text)}, "background": [], "attachments": [],
            "timestamp": timestamp,
            "harness": {"name": HARNESS, "surface": "desktop", "version": None},
            "model": {"name": None, "basis": None}, "author": author_of(text, {}, {}),
            "conversation": {"id": None, "title": None, "project": project, "onThread": None},
            "seenIn": [seen]}

    for folder, file, project, prompts, first_chat in lists.lists:
        words = [words_of(p) for p in prompts]
        often = collections.Counter(words)

        def when(i):   # a repeated text can't anchor its neighbours: any of its times may be meant
            known = lists.by_words.get(words[i]) or dates.get(words[i]) or set()
            return min(known) if words[i] and often[words[i]] == 1 and len(known) == 1 else None
        anchors = [when(i) for i in range(len(words))]
        for i, text in enumerate(prompts):
            if not words[i] or words[i] in times:
                continue
            sent = lists.by_words.get(words[i])
            if sent:
                timestamp = exact(min(sent), "ms", "prompt list")
            else:
                low = next((a for a in reversed(anchors[:i]) if a), first_chat)
                timestamp = between(low, next((a for a in anchors[i + 1:] if a), None))
            add(words[i], text, timestamp, project, folder, file, "aiService.prompts %d" % i)
    projects = {folder: project for folder, _, project, _, _ in lists.lists}
    for words, (folder, file, locator, text) in lists.where.items():
        if words not in times and words not in new:
            add(words, text, exact(min(lists.by_words[words]), "ms", "prompt list"),
                projects.get(folder), folder, file, locator)
    return list(new.values())


def span(timestamp):
    """How wide a timestamp is, in seconds: the narrower one is better."""
    if timestamp["utc"]:
        return 0
    if timestamp["precision"] != "range":
        return float("inf")
    return (from_iso(timestamp["latestUtc"]) - from_iso(timestamp["earliestUtc"])).total_seconds()


def month_of(timestamp):
    return (timestamp["utc"] or timestamp.get("latestUtc") or "undated")[:7]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--machine", required=True, help="short name, e.g. laptop")
    parser.add_argument("--state", required=True, action="append",
                        help="a globalStorage state.vscdb (repeatable)")
    parser.add_argument("--workspaces", help="the workspaceStorage folder of the same copy")
    parser.add_argument("--log", help="cursor_prompts_log.jsonl, for its better times")
    parser.add_argument("--db", required=True, help="prompt database; not in the repo")
    parser.add_argument("--sample", help="also write 50 random prompts here, to skim")
    args = parser.parse_args(argv)
    db = store.open_store(args.db)
    lists = read_lists(args.workspaces) if args.workspaces else Lists()
    log = read_log(args.log) if args.log else {}
    records, unread = [], 0
    for path in args.state:
        state = read_state(path)
        unread += state.unread_dates
        records += records_of(state, lists, log, args.machine, "/".join(Path(path).parts[-2:]))
    from_lists = list_records(lists, records, args.machine)
    records += from_lists
    saved = store.save(db, records)
    his = [r for r in records if r["author"]["kind"] == "me"]
    if args.sample:
        write_sample(args.sample, his, harness=HARNESS)
    count = lambda values: dict(sorted(collections.Counter(values).items()))
    wide = sorted(span(r["timestamp"]) / 86400 for r in his if r["timestamp"]["precision"] == "range")
    print(json.dumps({
        "records": len(records), "ids": len({r["id"] for r in records}), "saved": saved,
        "authors": count("%(kind)s: %(reason)s" % r["author"] for r in records),
        "onlyInLists": len(from_lists),
        "hisTimes": count(r["timestamp"].get("basis") or r["timestamp"]["precision"] for r in his),
        "medianDaysOfRange": round(wide[len(wide) // 2], 2) if wide else None,
        "widestRangeDays": round(wide[-1], 2) if wide else None,
        "hisModels": count(r["model"]["basis"] or "none" for r in his),
        "offThread": sum(1 for r in his if r["conversation"]["onThread"] is False),
        "withProject": sum(1 for r in his if r["conversation"]["project"]),
        "withAttachments": sum(1 for r in his if r["attachments"]),
        "withBackground": sum(1 for r in his if r["background"]),
        "unreadSentTimes": unread,
        "months": count(month_of(r["timestamp"]) for r in his),
    }, indent=1))


if __name__ == "__main__":
    main()
