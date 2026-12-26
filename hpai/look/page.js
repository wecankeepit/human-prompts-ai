/** The page over prompts.js: months, search, filters, and the prompts in their chats. Everything a prompt holds is put in as text, never as HTML. */
(() => {
  const all = window.PROMPTS, $ = (id) => document.getElementById(id), PAGE = 400;
  const NAMES = { 'claude-code': 'Claude Code', 'claude-cowork': 'Claude Cowork', codex: 'Codex', cursor: 'Cursor', opencode: 'opencode', hermes: 'Hermes', antigravity: 'Antigravity', 'gemini-cli': 'Gemini CLI' };
  const WHO = { 'other-session': 'Another AI session wrote this', subagent: 'An AI wrote this for a helper of its own', notification: 'The tool wrote this', scheduled: 'A schedule sent this', script: 'A program sent this', unknown: 'Unclear who wrote this' };
  const tool = (e) => NAMES[e.tool] || e.tool, mine = (e) => e.who === 'me';
  const when = (e) => { const t = e.at || e.to || e.from; return t ? new Date(t) : null; };
  const monthOf = (e) => { const d = when(e); return d ? d.getFullYear() * 12 + d.getMonth() : null; };
  const format = (options) => { const f = new Intl.DateTimeFormat(undefined, options); return (d) => f.format(d); };
  const day = format({ weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' }), clock = format({ hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
  const full = format({ dateStyle: 'medium', timeStyle: 'medium' }), monthName = format({ month: 'short' });
  const plural = (n, word) => `${n.toLocaleString()} ${word}${n === 1 ? '' : 's'}`;

  function make(tag, props = {}, ...inside) {
    const el = Object.assign(document.createElement(tag), props);
    el.append(...inside.filter((x) => x !== null));
    return el;
  }

  /** `text`, with every place that holds a searched word marked. */
  function marked(text, words) {
    if (!words.length) return [text];
    const parts = text.split(new RegExp(`(${words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')})`, 'gi'));
    return parts.map((part, i) => (i % 2 ? make('mark', { textContent: part }) : part));
  }

  function details(e) {
    const rows = [];
    const add = (name, value) => { if (value) rows.push(make('dt', { textContent: name }), make('dd', {}, value)); };
    if (e.at) add('Sent', `${full(new Date(e.at))}${{ ms: '', second: '', minute: ' (to the minute)' }[e.exact] ?? ''}`);
    else if (e.from && e.to) add('Sent', `between ${full(new Date(e.from))} and ${full(new Date(e.to))}`);
    else add('Sent', 'the tool kept no time');
    add('Answered by', e.model && (e.modelBasis === 'chat' ? `${e.model}, the last model chosen in this chat` : e.model));
    add('Found on', e.seen.join(', '));
    add('Attached', e.files.join(', '));
    for (const text of e.pasted) add('Pasted along', make('pre', { textContent: text }));
    add('Replaced', e.replaced && 'yes, by a later wording');
    add(mine(e) ? 'Kept because' : 'Set apart because', e.why);
    return make('dl', {}, ...rows);
  }

  function prompt(e, words) {
    const d = when(e), text = e.text || (e.files.length ? `(only a file: ${e.files.join(', ')})` : '(no words)');
    const el = make('details', { className: `prompt${mine(e) ? '' : ' machine'}` }, make('summary', {},
      make('time', { textContent: d ? clock(d) : '', dateTime: e.at || '' }),
      make('p', {}, mine(e) ? null : make('span', { className: 'why', textContent: WHO[e.who] || e.who }), ...marked(text, words))));
    el.addEventListener('toggle', () => { if (el.open && !el.querySelector('dl')) el.append(details(e)); });
    return el;
  }

  function choices(select, first, values, name = (v) => v) {
    select.append(make('option', { value: '', textContent: first }), ...[...new Set(values)].filter(Boolean).sort((a, b) => name(a).localeCompare(name(b)))
      .map((v) => make('option', { value: v, textContent: name(v) })));
  }

  let shown = PAGE;
  function found() {
    const words = $('words').value.toLowerCase().split(/\s+/).filter(Boolean);
    const rest = all.filter((e) => (!$('tool').value || e.tool === $('tool').value) && (!$('project').value || e.project === $('project').value)
      && words.every((w) => `${e.text}\n${e.title || ''}`.toLowerCase().includes(w)));
    return { words, rest, list: rest.filter((e) => mine(e) || $('machines').checked).reverse() };
  }

  /** The newest day first, and within a day each chat from its first prompt to its last, as it was typed. */
  function draw() {
    const { words, rest, list } = found(), days = new Map();
    for (const e of list.slice(0, shown)) {
      const d = when(e), key = d ? d.toDateString() : 'none';
      if (!days.has(key)) days.set(key, { d, chats: new Map() });
      const chats = days.get(key).chats, chat = `${e.tool} ${e.chat}`;
      if (!chats.has(chat)) chats.set(chat, []);
      chats.get(chat).unshift(e);
    }
    $('list').replaceChildren(...[...days.values()].flatMap(({ d, chats }) => [
      make('h2', { textContent: d ? day(d) : 'No date' }),
      ...[...chats.values()].map((entries) => make('section', { className: 'chat' },
        make('h3', {}, make('b', { textContent: tool(entries[0]) }), entries[0].project ? make('span', { textContent: entries[0].project }) : null,
          entries[0].title ? make('span', { textContent: `“${entries[0].title}”` }) : null),
        ...entries.map((e) => prompt(e, words))))]));
    [...$('list').querySelectorAll('h2')].forEach((h, i) => { const { d } = [...days.values()][i]; if (d) h.dataset.month = d.getFullYear() * 12 + d.getMonth(); });
    if (list.length > shown) {
      const more = make('button', { id: 'more', type: 'button', textContent: `Show ${Math.min(PAGE, list.length - shown)} more` });
      more.addEventListener('click', () => { shown += PAGE; draw(); });
      $('list').append(more);
    }
    const typed = rest.filter(mine).length, machines = rest.length - typed;
    $('count').textContent = `${plural(typed, 'prompt')} typed by a person. ${machines ? `${$('machines').checked ? 'Also shown' : 'Not shown'}: ${plural(machines, 'message')} that machines wrote or that nobody can be sure of.` : ''}`
      + (rest.length ? '' : ' Try fewer words or another tool.');
    months(rest);
  }

  function months(rest) {
    const known = all.map(monthOf).filter((m) => m !== null);
    if (!known.length) return;
    const first = known.reduce((a, b) => Math.min(a, b)), last = known.reduce((a, b) => Math.max(a, b)), counts = new Map();
    for (const e of rest) { const m = monthOf(e), c = counts.get(m) || [0, 0]; c[mine(e) ? 0 : 1] += 1; counts.set(m, c); }
    const top = Math.max(1, ...[...counts].filter(([m]) => m !== null).map(([, c]) => c[0] + c[1]));
    const bar = (kind, n) => { const i = make('i', { className: kind }); i.style.height = n ? `${Math.max(2, (n / top) * 78)}%` : 0; return i; };
    $('months').replaceChildren(...Array.from({ length: last - first + 1 }, (_, i) => {
      const m = first + i, [person, machine] = counts.get(m) || [0, 0], d = new Date(Math.floor(m / 12), m % 12);
      const label = `${monthName(d)}${i === 0 || m % 12 === 0 ? ` ${d.getFullYear()}` : ''}`;
      const button = make('button', { type: 'button', disabled: !person && !machine, title: `${plural(person, 'prompt')} typed, ${plural(machine, 'message')} by machines` }, bar('machine', machine), bar('person', person), make('span', { textContent: label }));
      button.addEventListener('click', () => {
        if (!$('list').querySelector(`[data-month="${m}"]`)) { shown = all.length; draw(); }
        $('list').querySelector(`[data-month="${m}"]`)?.scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
      });
      return button;
    }));
  }

  const typed = all.filter(mine), tools = new Set(typed.map(tool)), places = new Set(all.flatMap((e) => e.seen));
  $('sum').textContent = typed.length
    ? `${plural(typed.length, 'prompt')} from ${plural(tools.size, 'AI tool')} on ${plural(places.size, 'computer')}. ${plural(all.length - typed.length, 'message')} in the same files were set apart, because a machine probably wrote them.`
    : 'No prompts were found on this computer.';
  choices($('tool'), 'All tools', all.map((e) => e.tool), (v) => NAMES[v] || v);
  choices($('project'), 'All projects', all.map((e) => e.project));
  $('find').addEventListener('input', () => { shown = PAGE; draw(); });
  $('find').addEventListener('submit', (e) => e.preventDefault());
  draw();
})();
