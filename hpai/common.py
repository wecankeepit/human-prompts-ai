"""What the readers share: stable ids, links in a prompt, headings of one's own, and a sample to skim."""

import random
import re
import uuid

from hpai import store

# Every id is made from this and the tool's own id of the message, so reading again never makes a second copy.
NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "https://github.com/wecankeepit/human-prompts-ai")
URL = re.compile(r"https?://[^\s<>\"“”]+")
BACKGROUND = re.compile(r"\s*BACKGROUND[ \t]*:?[ \t]*\n", re.I)
ASK_ANY_CASE = re.compile(r"^[ \t]*FOREGROUND[ \t]*:?[ \t]*$", re.M | re.I)
ASK = re.compile(r"^[ \t]*(?:QUESTION|REQUEST|TASK)[ \t]*:?[ \t]*$", re.M)


def refs_of(text):
    found = (url.rstrip(".,;:!?)]}'") for url in URL.findall(text))
    return [{"kind": "url", "value": url} for url in dict.fromkeys(found)]


def split_background(text):
    """(the words, pasted background) of a prompt with a BACKGROUND heading and a second one, such as FOREGROUND.

    Both headings were typed, so splitting there is not a guess. Text without them stays whole.
    """
    start = BACKGROUND.match(text)
    if not start:
        return text, None
    ends = list(ASK_ANY_CASE.finditer(text, start.end())) or list(ASK.finditer(text, start.end()))
    if not ends:
        return text, None
    background, asked = text[start.end():ends[-1].start()].strip(), text[ends[-1].end():].strip()
    return (asked, background) if background and asked else (text, None)


def write_sample(path, records, size=50, seed=0, harness=""):
    """A few random prompts as Markdown, to see at a glance whether the right ones were kept."""
    chosen = random.Random(seed).sample(records, min(size, len(records)))

    def when(record):
        stamp = record["timestamp"]
        return (stamp["utc"] or stamp.get("earliestUtc") or "undated")[:16].replace("T", " ")
    parts = ["# %d random prompts from %s\n" % (len(chosen), harness)]
    for record in sorted(chosen, key=when):
        text = record["prompt"]["text"]
        text = text[:600] + " […]" if len(text) > 600 else text
        parts.append("**%s** · %s\n\n%s\n" % (when(record), record["conversation"]["title"] or "no title",
                                              "\n".join("> " + line for line in text.split("\n"))))
    store.refuse_repo(path).write_text("\n".join(parts), encoding="utf-8")
