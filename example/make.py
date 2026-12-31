"""Build the example site into example/dist: invented tool files, read by the real readers, shown on the real page.

    python3 example/make.py
    python3 -m http.server -d example/dist     # then open localhost:8000
"""

import collections
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
for name in ("XDG_CONFIG_HOME", "APPDATA", "LOCALAPPDATA"):   # or the readers would look in this computer's own settings
    os.environ.pop(name, None)

from hpai import gather, page, store  # noqa: E402
import invent  # noqa: E402
import story  # noqa: E402

CODE = "https://github.com/wecankeepit/human-prompts-ai"


def once(text, old, new):
    assert text.count(old) == 1, old
    return text.replace(old, new)


def check(db):
    """Every prompt of the story is found once, and nothing that a machine wrote passes for the person's."""
    said = collections.Counter()
    for *_, messages in story.CHATS:
        said.update(words.split("FOREGROUND\n")[-1] for _, who, words, *_ in messages if who == "me")
    found = collections.Counter(json.loads(text)["prompt"]["text"] for (text,) in db.execute(
        "SELECT record FROM prompts WHERE author = 'me'"))
    assert found == said, "missing: %s, extra: %s" % (said - found, found - said)


def main():
    dist, site = HERE / "dist", json.loads((HERE / "site.json").read_text())
    shutil.rmtree(dist, ignore_errors=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        db = store.open_store(Path(folder) / "prompts.db")
        for machine, home in sorted(invent.write_homes(Path(folder) / "homes").items()):
            report = gather.gather(db, home, machine)
            assert not report["failed"], report
            print(json.dumps(report))
        check(db)
        page.write(db, dist)
        db.close()
    dist.chmod(0o755)

    html = (dist / "index.html").read_text(encoding="utf-8")
    html = once(html, '<p id="about"></p>', '<p id="about">An example. This person is invented, and so is every word they typed. '
                'The program that found the prompts is real: it read made-up files of seven AI tools on two computers. '
                f'<a href="{CODE}" target="_blank" rel="noopener">Get it for your own prompts</a></p>')
    if site["server"]:
        html = once(html, "</body>", '<script type="module" src="box.js"></script>\n</body>')
        (dist / "box.js").write_text(once((HERE / "box.js").read_text(), "@SERVER@", site["server"]))
        (dist / "wikiware").mkdir()
        for file in (HERE / "wikiware").glob("*.js"):
            shutil.copy(file, dist / "wikiware")
        # How the program and this page came to be, for the question marks beside their parts.
        subprocess.run(["node", "functions/wikiware/story.js", "../annotations.json", "story.parts.json", "dist/story.json"], cwd=HERE, check=True)
    (dist / "index.html").write_text(html, encoding="utf-8")
    shutil.copy(HERE / "site.json", HERE / "functions" / "site.json")


if __name__ == "__main__":
    main()
