"""Turn the local database into a page: plain files that open from disk, with no server and no network."""

import json
import shutil
from pathlib import Path

FILES = Path(__file__).with_name("look")


def entry_of(record):
    """What the page shows of one record."""
    stamp, talk = record["timestamp"], record["conversation"]
    return {
        "id": record["id"], "text": record["prompt"]["text"],
        "at": stamp["utc"], "from": stamp.get("earliestUtc"), "to": stamp.get("latestUtc"), "exact": stamp["precision"],
        "tool": record["harness"]["name"], "model": record["model"].get("name"), "modelBasis": record["model"].get("basis"),
        "who": record["author"]["kind"], "why": record["author"]["reason"],
        "chat": talk["id"], "title": talk["title"], "project": talk["project"], "replaced": talk.get("onThread") is False,
        "pasted": [part["text"] for part in record["background"]],
        "files": [part["name"] or part["mime"] or "file" for part in record["attachments"]],
        "seen": sorted({place["machine"] for place in record["seenIn"]}),
    }


def write(db, folder):
    """Write the page into `folder` and return the file to open. Only its owner can read it."""
    entries = [entry_of(json.loads(text)) for (text,) in db.execute("SELECT record FROM prompts")]
    entries.sort(key=lambda e: (e["at"] or e["to"] or e["from"] or "", e["id"]))
    folder = Path(folder)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    for file in ("index.html", "page.css", "page.js"):
        shutil.copyfile(FILES / file, folder / file)
    data = json.dumps(entries, ensure_ascii=False, separators=(",", ":"))
    (folder / "prompts.js").write_text("window.PROMPTS = %s;\n" % data, encoding="utf-8")
    return folder / "index.html"
