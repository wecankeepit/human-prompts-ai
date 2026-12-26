"""Read every AI tool on this computer into one local database, and make a page to look through it.

    python3 -m hpai.gather --machine laptop

The tools' files are only read, never changed, and nothing leaves the computer. What it finds goes in
~/.human-prompts-ai: `prompts.db`, and `page/index.html` to open in a browser. Run it again whenever you
like: a prompt it already has is not added twice, and one whose tool has since deleted it stays.
One tool that can't be read doesn't stop the others. The report has counts only, never prompt text.
"""

import argparse
import collections
import json
import shutil
import sys
import tempfile
from pathlib import Path

from hpai import claude_code, cursor, page, small_tools, store
from hpai.snapshot import appdata_dir, backup_sqlite, local_appdata_dir

FOLDER = Path.home() / ".human-prompts-ai"


def read_claude_code(home, machine, problems):
    titles = {}
    for folder in (appdata_dir(home) / "Claude" / "claude-code-sessions",
                   *sorted((local_appdata_dir(home) / "Claude-Data").glob("*/claude-code-sessions"))):
        titles.update(claude_code.titles_in(folder))
    return claude_code.collect([home / ".claude" / "projects"], machine, titles, problems)[0]


def read_cursor(home, machine, problems):
    """Cursor may have its databases open, so they are copied to a temporary folder first."""
    user = appdata_dir(home) / "Cursor" / "User"
    main = user / "globalStorage" / "state.vscdb"
    if not main.is_file():
        return []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        for file in (main, *sorted(user.glob("workspaceStorage/*/state.vscdb*")),
                     *sorted(user.glob("workspaceStorage/*/workspace.json"))):
            if file.name not in ("state.vscdb", "state.vscdb.backup", "workspace.json"):
                continue
            copy = Path(folder) / file.relative_to(user)
            copy.parent.mkdir(parents=True, exist_ok=True)
            if file.suffix == ".json":
                shutil.copyfile(file, copy)
            else:
                backup_sqlite(str(file), str(copy))
        lists = cursor.read_lists(Path(folder) / "workspaceStorage")
        state = cursor.read_state(Path(folder) / "globalStorage" / "state.vscdb")
    records = cursor.records_of(state, lists, {}, machine, "globalStorage/state.vscdb")
    return records + cursor.list_records(lists, records, machine)


def small_tool(name):
    return lambda home, machine, problems: small_tools.collect([home], machine, [name], problems)[0]


TOOLS = {"claude-code": read_claude_code, "cursor": read_cursor, **{name: small_tool(name) for name in small_tools.TOOLS}}


def gather(db, home, machine, tools=TOOLS):
    """Read every tool in one home folder into the database. Returns the counts."""
    report, problems = {"machine": machine, "read": {}, "failed": {}}, collections.Counter()
    for name, read in tools.items():
        try:
            records = read(Path(home), machine, problems)
            store.save(db, records)
        except (Exception, SystemExit) as error:   # its message could quote a prompt, so only its kind is told
            report["failed"][name] = type(error).__name__
            continue
        if records:
            typed = sum(1 for r in records if r["author"]["kind"] == "me")
            report["read"][name] = {"typed by a person": typed, "written by machines or unclear": len(records) - typed}
    return {**report, "problems": dict(problems)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--machine", required=True, help="short name for this computer, e.g. laptop")
    parser.add_argument("--home", type=Path, default=Path.home(), help="another home folder, or a snapshot's `files` folder")
    parser.add_argument("--folder", type=Path, default=FOLDER, help="where the database and the page go")
    args = parser.parse_args(argv)
    db = store.open_store(args.folder / "prompts.db")
    report = gather(db, args.home, args.machine)
    made = page.write(db, args.folder / "page")
    print(json.dumps(report, indent=1))
    print("Open %s" % made)
    return 1 if report["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
