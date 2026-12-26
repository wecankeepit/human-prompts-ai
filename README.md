# human-prompts-ai

Finds every prompt you have typed to the AI tools on your own computer, and keeps them in one place that only you can read.

Try it: [human-prompts-ai-wecankeepit.web.app](https://human-prompts-ai-wecankeepit.web.app), the page with an invented person's prompts.

Your prompts are scattered over a dozen hidden folders, in a different format for each tool, and tools delete or rewrite them as they please. This program reads them all:

| Tool | What it reads |
|---|---|
| Claude Code, Claude Cowork | transcripts, with prompts that waited in the queue and answers typed to a question |
| Codex | sessions, also compressed and archived ones |
| Cursor | its databases, with times worked out again where Cursor lost them |
| opencode, Hermes | their databases |
| Antigravity | its databases, transcripts and search index |
| Gemini CLI | logs and chats |

## Use it

Python 3.11 or later, nothing to install. Run it in a copy of this repository:

    python3 -m hpai.gather --machine laptop

It only reads the tools' files, and sends nothing anywhere. The result is in `~/.human-prompts-ai`: a database, `prompts.db`, and `page/index.html`, which opens in a browser without a
server. Run it again whenever you like. A prompt is never added twice, and one that its tool has since deleted stays. For Codex's compressed files, Python before 3.14 also needs `pip install zstandard`.

More than one computer: copy one computer's snapshot to the other and read it with `--home`.

    python3 -m hpai.snapshot --machine laptop                                       # copies the tools' records into a dated folder, without saved logins
    python3 -m hpai.gather --machine laptop --home <that folder>/files              # on the other computer

**Your prompts are private.** They hold whatever you once pasted, passwords included. The program refuses to write them inside this repository; keep the database and the page off shared disks too.

## Who wrote it

Collecting is the easy part. In these files most "user" messages can be by machines: notices, other AI sessions, helpers that an AI started, schedules, buttons, summaries. Some are even labelled
as human. So each message gets an author and the reason for it, by plain rules and no AI:

| `author.kind` | Written by |
|---|---|
| `me` | the person at the keyboard |
| `subagent`, `other-session` | another AI |
| `notification` | the tool: notices, summaries, buttons, replies it suggested |
| `scheduled`, `script` | a schedule or a program |
| `unknown` | nobody can be sure |

Nothing is thrown away. A wrong rule can be repaired and the files read again. In the code, "his" words are those of `me`, whoever runs it.

## What is kept of a prompt

```json
{
  "id": "made from the tool's own id of the message, so the same prompt on two computers is one prompt",
  "prompt": { "text": "...", "refs": [{ "kind": "url", "value": "..." }] },
  "background": [{ "text": "pasted text, only where the tool or a heading marks it", "basis": "marked" }],
  "attachments": [{ "name": "...", "mime": "...", "bytes": 0, "sha256": "...", "stored": false }],
  "timestamp": { "utc": "...", "precision": "ms, second, minute, range or unknown: never a guess that looks exact" },
  "harness": { "name": "codex", "surface": "desktop", "version": "..." },
  "model": { "name": "...", "basis": "where that is known from" },
  "author": { "kind": "me", "reason": "..." },
  "conversation": { "id": "...", "title": "...", "project": "..." },
  "seenIn": [{ "machine": "laptop", "file": "...", "locator": "...", "sha256": "..." }]
}
```

## What is where

```
hpai/gather.py       reads every tool into the database and makes the page
hpai/claude_code.py  hpai/cursor.py  hpai/small_tools.py    the readers
hpai/snapshot.py     copies the tools' records, databases in use included
hpai/page.py  hpai/look/    the page
example/             an invented person: story.py is what they typed, invent.py writes it into files like the real tools', make.py builds the site
tests/               python3 -m pytest
```

    python3 example/make.py                   # builds example/dist, and fails if a prompt is missed or a machine's words pass for the person's
    python3 -m http.server -d example/dist    # then open localhost:8000

The prompt box at the foot of the example asks through the function in `example/functions`; `example/site.json` says where that is. Without it the page works, without the box.

These tools change how they keep their records often, and without notice. When one does, its reader finds less or nothing until its rules are repaired.

## License

[CC0](LICENSE.md): do what you like with it.
