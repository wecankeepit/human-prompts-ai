/** Settings of the shared prompt box. What differs per host is in ../site.json, which make.py copies here. */
const site = require('./site.json');

module.exports = {
  site: { address: site.address, label: new URL(site.address).host, origins: [site.address], back: '/' },
  marks: { ip: 'human-prompts-ai-ip', work: 'human-prompts-ai', seal: 'human-prompts-ai-seal' },
  secrets: ['OPENROUTER_SEAL'],
  limits: site.limits,
  ...(site.gateway ? { gateway: site.gateway } : {}),
  copilot: { clientId: '' },
  web: { agent: 'human-prompts-ai-example/1.0 (https://wecankeepit.org)' },
  box: {
    // The sealing words are in functions/.env, not in Secret Manager.
    secrets: [],
    ...(site.database ? { database: site.database } : {}),
    ...(site.report ? { report: site.report } : {}),
    source: { repo: 'wecankeepit/human-prompts-ai', files: /^(README\.md|hpai\/[\w.]+|hpai\/look\/[\w.]+|tests\/[\w.]+|example\/(story|invent|make)\.py|example\/box\.js)$/ },
    about: `The site is the example of human-prompts-ai, a program that finds every prompt a person has typed to the AI tools on their own computers (Claude Code, \
Claude Cowork, Codex, Cursor, opencode, Antigravity, Hermes, Gemini CLI) and keeps them in one private place on that computer. The person on this page is invented, and so is \
every prompt; the program that found and sorted them is the real one. The code is at github.com/wecankeepit/human-prompts-ai. Contact: ionoff.com@proton.me.

The hard part is telling who wrote a message. In those tools' files, much that is stored as a "user" message was written by a machine: notices, other AI sessions, helpers that \
an AI started, schedules. The program sets those apart, each with its reason.

Parts of the page: a bar for each month (the person's prompts, and above them what machines wrote), a search field, a choice of tool and of project, a box to tick that shows \
what machines wrote, and the prompts, newest day first, grouped by chat. A click on a prompt shows its time, model, attachments, pasted text and why it was kept or set apart. \
All the invented prompts are in example/story.py. You can't search or tick for the visitor; say where they find it.`,
    look: 'Colors are variables on :root: --bg, --ink, --dim (quiet text), --line, --field, --person (what the person typed), --machine (what machines wrote). --words is the typeface of the prompts, --even that of the machines. A prompt is .prompt p, one by a machine .prompt.machine p; a chat is .chat, a day h2, the bars #months.',
  },
};
