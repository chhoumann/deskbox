// The pages of the admin console. Each view is a function that returns HTML text; clicks and edits go through `on`.
const root = document.getElementById('root');
let all = null, note = null, dialog = null, drawer = null, busy = false;
const view = {};  // what each page remembers while it is open: filters, page, selection, drafts
const open_ = {identity: false, governance: false, integrations: false, operations: false};
const esc = (t) => String(t).replace(/[&<>"]/g, (c) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
const path = () => location.pathname.replace(/^\/app\/?/, '') || 'overview';
const say = (word) => word[0].toUpperCase() + word.slice(1);

async function api(action, body) {
  const reply = await (await fetch('/app/api/' + action, {method: 'POST', body: JSON.stringify(body || {})})).json();
  note = reply.error ? {kind: 'error', text: reply.error} : reply.ok ? {kind: 'ok', text: reply.ok} : null;
  return !reply.error;
}
async function load() { all = await (await fetch('/app/api/all')).json(); }
async function act(action, body) {  // one at a time, so that a double click does nothing twice
  if (busy) return false;
  busy = true; draw();
  const ok = await api(action, body);
  await load();
  busy = false;
  return ok;
}
function go(to) { history.pushState({}, '', '/app/' + to); note = null; dialog = null; drawer = null; draw(); document.querySelector('main')?.scrollTo(0, 0); }
window.onpopstate = () => { note = null; dialog = null; drawer = null; draw(); };

// ------------------------------------------------------------ parts
const options = (values, chosen, any) => (any ? `<option value="">${any}</option>` : '') +
  values.map((v) => `<option ${v === chosen ? 'selected' : ''}>${esc(v)}</option>`).join('');
const field = (label, control, top) => `<div class="field ${top ? 'top' : ''}"><span>${label}</span><span>${control}</span></div>`;
const text = (key, value, label, size = 36, type = 'text') =>
  `<input type="${type}" data-edit="${key}" value="${esc(value)}" aria-label="${label}" size="${size}" spellcheck="false" autocomplete="off">`;
const tick = (key, on, label) => `<label><input type="checkbox" data-edit="${key}" ${on ? 'checked' : ''}>${label}</label>`;
const button = (what, label, more = '') => `<button data-do="${what}" ${busy ? 'disabled' : ''} ${more}>${label}</button>`;
// The message stands in the dialog if one is open, and not also behind it.
const said = (inFront = false) => note && inFront === Boolean(dialog || drawer) ? `<div class="note ${note.kind}" role="alert"><span>${esc(note.text)}</span>${button('unnote', 'Dismiss')}</div>` : '';

function pager(v, count, size) {
  const last = Math.max(1, Math.ceil(count / size));
  v.page = Math.min(v.page || 1, last);
  const near = [...new Set([1, v.page - 1, v.page, v.page + 1, last])].filter((p) => p >= 1 && p <= last);
  let out = '', before = 0;
  for (const p of near) {
    if (p > before + 1) out += '<span>…</span>';
    out += button('page:' + p, p, `class="${p === v.page ? 'on' : ''}" aria-label="Page ${p}"`);
    before = p;
  }
  const from = count ? (v.page - 1) * size + 1 : 0;
  return `<div class="pages">${button('page:' + (v.page - 1), 'Previous', v.page === 1 ? 'disabled' : '')}${out}
    ${button('page:' + (v.page + 1), 'Next', v.page === last ? 'disabled' : '')}<span>&nbsp;${from} to ${Math.min(count, v.page * size)} of ${count}</span></div>`;
}

// ------------------------------------------------------------ pages
const pages = {
  overview() {
    const ws = all.ws;
    const tiles = [['Accounts', ws.users.length], ['Pending requests', ws.requests.filter((r) => r.status === 'pending').length],
      ['Roles', ws.roles.length], ['Webhooks', ws.webhooks.length]];
    return `<h1>Overview</h1><div class="tiles">${tiles.map(([l, n]) => `<div class="card"><b>${n}</b>${l}</div>`).join('')}</div>`;
  },

  users() {
    const v = view.users ||= {search: '', department: '', site: '', status: '', type: '', sort: 'name', up: true, page: 1, chosen: new Set()};
    const found = all.ws.users.filter((u) => (!v.department || u.department === v.department) && (!v.site || u.site === v.site) &&
      (!v.status || u.status === v.status.toLowerCase()) && (!v.type || u.type === v.type.toLowerCase()) &&
      (u.name + ' ' + u.email + ' ' + u.number).toLowerCase().includes(v.search.toLowerCase()));
    found.sort((a, b) => (a[v.sort] < b[v.sort] ? -1 : a[v.sort] > b[v.sort] ? 1 : a.number < b.number ? -1 : 1) * (v.up ? 1 : -1));
    const foot = pager(v, found.length, 12), shown = found.slice((v.page - 1) * 12, v.page * 12);
    view.users.shown = shown.map((u) => u.id);
    const head = [['name', 'Name'], ['number', 'Number'], ['department', 'Department'], ['site', 'Site'], ['type', 'Type'], ['status', 'Status'], ['seen', 'Last sign-in']]
      .map(([k, l]) => `<th>${button('sort:' + k, l + (v.sort === k ? (v.up ? ' ▲' : ' ▼') : ''))}</th>`).join('');
    return `<h1>Accounts</h1>${said()}<div class="bar">${text('users.search', v.search, 'Search', 22).replace('<input', '<input placeholder="Search"')}
      <select data-edit="users.department" aria-label="Department">${options(all.departments, v.department, 'All departments')}</select>
      <select data-edit="users.site" aria-label="Site">${options(all.sites, v.site, 'All sites')}</select>
      <select data-edit="users.type" aria-label="Type">${options(['Person', 'Service'], v.type, 'All types')}</select>
      <select data-edit="users.status" aria-label="Status">${options(['Active', 'Suspended', 'Invited'], v.status, 'Any status')}</select></div>
      <div class="bar"><b>${v.chosen.size} selected</b>${button('ask-suspend', 'Suspend', v.chosen.size ? '' : 'disabled')}
      ${button('restore', 'Restore', v.chosen.size ? '' : 'disabled')}${button('unselect', 'Clear selection', v.chosen.size ? '' : 'disabled')}</div>
      <table><thead><tr><th><input type="checkbox" data-do="choose-page" aria-label="Select this page" ${shown.length && shown.every((u) => v.chosen.has(u.id)) ? 'checked' : ''}></th>${head}</tr></thead><tbody>
      ${shown.map((u) => `<tr><td><input type="checkbox" data-do="choose:${u.id}" aria-label="Select ${esc(u.name)} ${u.number}" ${v.chosen.has(u.id) ? 'checked' : ''}></td>
        <td>${button('go:users/' + u.id, esc(u.name), 'class="link"')}</td><td>${u.number}</td><td>${u.department}</td><td>${u.site}</td>
        <td><span class="tag ${u.type}">${say(u.type)}</span></td><td><span class="tag ${u.status}">${say(u.status)}</span></td><td>${u.seen || 'never'}</td></tr>`).join('')}
      </tbody></table>${foot}`;
  },

  user(id) {
    const u = all.ws.users.find((x) => x.id === id);
    if (!u) return '<h1>No such account</h1>';
    const d = view.user?.id === id ? view.user : (view.user = {id, roles: [...u.roles], site: u.site, add: ''});
    const free = all.ws.roles.map((r) => r.name).filter((r) => !d.roles.includes(r)).sort();
    return `<h1>${esc(u.name)}</h1>${said()}<div class="card">${field('Number', u.number)}${field('E-mail', esc(u.email))}${field('Department', u.department)}
      ${field('Type', say(u.type))}${field('Status', `<span class="tag ${u.status}">${say(u.status)}</span> ${esc(u.reason)}`)}${field('Two-step sign-in', u.mfa ? 'On' : 'Off')}
      ${field('Last sign-in', u.seen || 'never')}
      ${field('Site', `<select data-edit="user.site" aria-label="Site">${options(all.sites, d.site)}</select>`)}
      ${field('Roles', `<span class="chips">${d.roles.map((r) => `<span class="chip">${esc(r)}${button('drop-role:' + r, '✕', `aria-label="Remove role ${esc(r)}"`)}</span>`).join('') || 'None'}</span>`, true)}
      ${field('Add a role', `<select data-edit="user.add" aria-label="Role to add">${options(free, d.add, 'Choose')}</select> ${button('add-role', 'Add', d.add ? '' : 'disabled')}`)}
      <div class="foot">${button('go:users', 'Back to accounts')}${button('save-user', 'Save account', 'class="main"')}</div></div>`;
  },

  roles() {
    return `<h1>Roles</h1>${said()}<div class="bar"><span class="grow"></span>${button('go:roles/new', 'New role', 'class="main"')}</div>
      <table><thead><tr><th>Name</th><th>Description</th><th>Based on</th><th>Accounts</th><th></th></tr></thead><tbody>
      ${all.ws.roles.map((r) => `<tr><td>${button('go:roles/' + r.id, esc(r.name), 'class="link"')}</td><td>${esc(r.description)}</td><td>${esc(r.base || '-')}</td>
        <td>${all.ws.users.filter((u) => u.roles.includes(r.name)).length}</td><td>${r.builtin ? 'Built-in' : button('delete-role:' + r.id, 'Delete')}</td></tr>`).join('')}</tbody></table>`;
  },

  role(id) {
    const r = all.ws.roles.find((x) => x.id === id) || {name: '', description: '', base: 'viewer', permissions: {}, builtin: false};
    const d = view.role?.id === id ? view.role : (view.role = {id, name: r.name, description: r.description, base: r.base, permissions: {...r.permissions}, open: new Set()});
    const cell = (res, a) => {
      const now = d.permissions[`${res}.${a}`] || 'inherit';
      return `<td><button class="cell ${now}" data-do="turn:${res}.${a}" ${r.builtin ? 'disabled' : ''} aria-label="${res} ${a}: ${now}">${say(now)}</button></td>`;
    };
    return `<h1>${id === 'new' ? 'New role' : esc(r.name)}</h1>${said()}<div class="card">
      ${field('Name', text('role.name', d.name, 'Name'))}${field('Description', text('role.description', d.description, 'Description', 60))}
      ${field('Based on', `<select data-edit="role.base" aria-label="Based on">${options(all.ws.roles.filter((x) => x.builtin).map((x) => x.name), d.base)}</select>`)}
      <h2>Permissions</h2><table class="matrix"><thead><tr><th>Resource</th>${all.actions.map((a) => `<th>${say(a)}</th>`).join('')}</tr></thead><tbody>
      ${all.groups.map(([g, members]) => `<tr class="group"><td colspan="${all.actions.length + 1}">${button('fold:' + g, `${d.open.has(g) ? '▾' : '▸'} ${g}`, 'class="link"')}</td></tr>` +
        (d.open.has(g) ? members.map((m) => `<tr><td>&nbsp;&nbsp;&nbsp;${m}</td>${all.actions.map((a) => cell(m, a)).join('')}</tr>`).join('') : '')).join('')}</tbody></table>
      <div class="foot">${button('go:roles', 'Back to roles')}${r.builtin ? '' : button('save-role', 'Save role', 'class="main"')}</div></div>`;
  },

  requests() {
    const v = view.requests ||= {status: 'Pending', page: 1};
    const found = all.ws.requests.filter((r) => !v.status || r.status === v.status.toLowerCase());
    const foot = pager(v, found.length, 12);
    return `<h1>Access requests</h1>${said()}<div class="bar"><select data-edit="requests.status" aria-label="Status">${options(['Pending', 'Approved', 'Rejected'], v.status, 'Any status')}</select></div>
      <table><thead><tr><th>Request</th><th>Account</th><th>Role</th><th>Asked on</th><th>Status</th><th></th></tr></thead><tbody>
      ${found.slice((v.page - 1) * 12, v.page * 12).map((r) => `<tr><td>${r.number}</td><td>${esc(all.ws.users.find((u) => u.id === r.user).name)}</td><td>${r.role}</td>
        <td>${r.day}</td><td><span class="tag ${r.status}">${say(r.status)}</span> ${r.code}</td><td>${button('open:' + r.id, 'Open', `aria-label="Open ${r.number}"`)}</td></tr>`).join('')}</tbody></table>${foot}`;
  },

  policies() {
    return `<h1>Policies</h1>${said()}<table><thead><tr><th>Name</th><th>Version</th><th>Last comment</th></tr></thead><tbody>
      ${all.ws.policies.map((p) => `<tr><td>${button('go:policies/' + p.id, p.name, 'class="link"')}</td><td>${p.document.version}</td><td>${esc(p.history.at(-1).comment)}</td></tr>`).join('')}</tbody></table>`;
  },

  policy(id) {
    const p = all.ws.policies.find((x) => x.id === id);
    if (!p) return '<h1>No such policy</h1>';
    const d = view.policy?.id === id && view.policy.version === p.document.version ? view.policy
      : (view.policy = {id, version: p.document.version, text: JSON.stringify(p.document, null, 2), comment: ''});
    return `<h1>${p.name}, version ${p.document.version}</h1>${said()}<div class="card">
      <textarea class="code" data-edit="policy.text" aria-label="Policy document" spellcheck="false">${esc(d.text)}</textarea><br><br>
      ${field('Comment', text('policy.comment', d.comment, 'Comment', 60))}
      <div class="foot">${button('go:policies', 'Back to policies')}${button('check-policy', 'Check')}${button('save-policy', 'Save new version', 'class="main"')}</div></div>`;
  },

  audit() {
    const v = view.audit ||= {type: '', page: 1};
    const found = all.ws.audit.filter((e) => !v.type || e.type === v.type), foot = pager(v, found.length, 15);
    return `<h1>Audit log</h1><div class="bar"><select data-edit="audit.type" aria-label="Event type">${options(all.audit_types, v.type, 'All event types')}</select></div>
      <table><thead><tr><th>Day</th><th>Event type</th><th>Actor</th><th>Target</th><th>Address</th></tr></thead><tbody>
      ${found.slice((v.page - 1) * 15, v.page * 15).map((e) => `<tr><td>${e.day}</td><td>${e.type}</td><td>${esc(e.actor)}</td><td>${esc(e.target)}</td><td>${e.address}</td></tr>`).join('')}</tbody></table>${foot}`;
  },

  exports() {
    const d = view.exports ||= {start: '', end: '', types: new Set(), format: 'CSV table', addresses: false, redact: true, reason: ''};
    const now = Date.now() / 1000, late = all.ws.exports.filter((e) => e.ready_at > now);
    if (late.length) setTimeout(() => { if (path() === 'exports') draw(); }, (late[0].ready_at - now) * 1000 + 200);
    return `<h1>Audit exports</h1>${said()}<div class="card">
      ${field('First day', text('exports.start', d.start, 'First day', 14, 'date'))}${field('Last day', text('exports.end', d.end, 'Last day', 14, 'date'))}
      ${field('Event types', `<span class="checks">${all.audit_types.map((t) => `<label><input type="checkbox" data-do="export-type:${t}" ${d.types.has(t) ? 'checked' : ''}>${t}</label>`).join('')}</span>`, true)}
      ${field('Format', `<select data-edit="exports.format" aria-label="Format">${options(['CSV table', 'JSON bundle'], d.format)}</select>`)}
      ${field('Options', tick('exports.addresses', d.addresses, 'Include addresses') + '&nbsp;&nbsp;&nbsp;' + tick('exports.redact', d.redact, 'Hide actor names'))}
      ${field('Reason', text('exports.reason', d.reason, 'Reason', 16))}
      <div class="foot">${button('start-export', 'Start export', 'class="main"')}</div></div>
      <table><thead><tr><th>Export</th><th>File</th><th>Days</th><th>Events</th><th></th></tr></thead><tbody>
      ${all.ws.exports.map((e) => `<tr><td>${e.id}</td><td>${e.file}</td><td>${e.settings.from} to ${e.settings.to}</td><td>${e.rows}</td>
        <td>${e.ready_at > now ? 'Preparing…' : `<a href="/app/download/${e.id}" download="${e.file}">Download</a>`}</td></tr>`).join('') || '<tr><td colspan="5">No exports yet</td></tr>'}</tbody></table>`;
  },

  webhooks() {
    return `<h1>Webhooks</h1>${said()}<div class="bar"><span class="grow"></span>${button('go:webhooks/new', 'New webhook', 'class="main"')}</div>
      <table><thead><tr><th>Name</th><th>Address</th><th>Events</th><th>Last test</th><th>State</th><th></th></tr></thead><tbody>
      ${all.ws.webhooks.map((w) => `<tr><td>${button('go:webhooks/' + w.id, w.name, 'class="link"')}</td><td>${esc(w.url)}</td><td>${w.events.length}</td><td>${w.tested ? 'Succeeded' : 'None'}</td>
        <td><span class="tag ${w.enabled ? 'on' : ''}">${w.enabled ? 'On' : 'Off'}</span></td><td>${button('delete-webhook:' + w.id, 'Delete')}</td></tr>`).join('')}</tbody></table>`;
  },

  webhook(id) {
    const w = all.ws.webhooks.find((x) => x.id === id) || {name: '', url: '', events: [], algorithm: 'sha1', secret: '', header: '', enabled: false};
    const d = view.webhook?.id === id ? view.webhook : (view.webhook = {id, ...w, events: new Set(w.events), id});
    return `<h1>${id === 'new' ? 'New webhook' : w.name}</h1>${said()}<div class="card">
      ${field('Name', text('webhook.name', d.name, 'Name'))}${field('Address', text('webhook.url', d.url, 'Address', 60))}
      ${field('Events', `<span class="checks">${all.events.map((e) => `<label><input type="checkbox" data-do="hook-event:${e}" ${d.events.has(e) ? 'checked' : ''}>${e}</label>`).join('')}</span>`, true)}
      ${field('Signature algorithm', `<select data-edit="webhook.algorithm" aria-label="Signature algorithm">${options(['sha1', 'sha256', 'sha512'], d.algorithm)}</select>`)}
      ${field('Secret', text('webhook.secret', d.secret, 'Secret'))}${field('Extra header', text('webhook.header', d.header, 'Extra header', 40))}
      ${field('State', tick('webhook.enabled', d.enabled, 'On'))}${field('Last test', w.tested ? 'Succeeded' : 'None')}
      <div class="foot">${button('go:webhooks', 'Back to webhooks')}${button('test-webhook', 'Send test', id === 'new' ? 'disabled' : '')}${button('save-webhook', 'Save webhook', 'class="main"')}</div></div>`;
  },
};

pages.maintenance = () => {
  const v = view.maintenance ||= {service: Object.keys(all.ws.maintenance)[0]};
  v.days ||= all.ws.maintenance[v.service].map((d) => [...d].map(Number));
  return `<h1>Maintenance windows</h1>${said()}<div class="bar"><select data-edit="maintenance.service" aria-label="Service">${options(Object.keys(all.ws.maintenance), v.service)}</select>
    <span class="grow"></span>${button('undo-maintenance', 'Undo changes')}${button('save-maintenance', 'Save windows', 'class="main"')}</div>
    <div class="card"><canvas id="calendar" width="980" height="${CAL.top + 7 * CAL.h + 4}" role="img" aria-label="Calendar"></canvas></div>`;
};
pages.network = () => {
  const v = view.network ||= {links: structuredClone(all.ws.network.links), chosen: -1};
  return `<h1>Network map</h1>${said()}<div class="bar">${button('remove-link', 'Remove link', v.chosen < 0 ? 'disabled' : '')}<span class="grow"></span>
    ${button('undo-network', 'Undo changes')}${button('save-network', 'Save map', 'class="main"')}</div>
    <div class="card"><canvas id="map" width="980" height="520" role="img" aria-label="Map"></canvas></div>`;
};

pages.latency = () => {
  const v = view.latency ||= {marks: structuredClone(all.ws.latency.marks), chosen: -1, from: 0, to: 1440, tool: 'Move'};
  return `<h1>Latency on ${all.ws.latency.day}</h1>${said()}<div class="bar">${['Move', 'Mark'].map((t) => button('chart-tool:' + t, t, `class="${v.tool === t ? 'main' : ''}"`)).join('')}
    ${button('whole-day', 'Whole day')}${button('remove-mark', 'Remove mark', v.chosen < 0 ? 'disabled' : '')}<span class="grow"></span>${button('undo-latency', 'Undo changes')}${button('save-latency', 'Save marks', 'class="main"')}</div>
    <div class="card"><canvas id="chart" width="980" height="440" role="img" aria-label="Chart"></canvas></div>`;
};
// ------------------------------------------------------------ a chart, to be zoomed with the wheel
const AREA = {left: 50, top: 10, w: 920, h: 390, most: 800};
const minuteX = (m) => AREA.left + (m - view.latency.from) / (view.latency.to - view.latency.from) * AREA.w;
const clock = (m) => String(Math.floor(m / 60)).padStart(2, '0') + ':' + String(m % 60).padStart(2, '0');
function drawChart(c) {
  const g = c.getContext('2d'), v = view.latency, d = all.ws.latency, wide = AREA.w / (v.to - v.from), y = (ms) => AREA.top + AREA.h * (1 - ms / AREA.most);
  g.clearRect(0, 0, c.width, c.height);
  g.font = '12px "Noto Sans"'; g.textBaseline = 'middle';
  for (let ms = 0; ms <= AREA.most; ms += 100) {
    g.fillStyle = '#5b6675'; g.textAlign = 'right'; g.fillText(ms, AREA.left - 6, y(ms));
    g.strokeStyle = '#e4e8ee'; g.beginPath(); g.moveTo(AREA.left, y(ms) + 0.5); g.lineTo(AREA.left + AREA.w, y(ms) + 0.5); g.stroke();
  }
  g.save(); g.beginPath(); g.rect(AREA.left, 0, AREA.w, c.height); g.clip();
  const all_ = v.drag?.mark ? [...v.marks, v.drag.mark] : v.marks;
  all_.forEach(([a, b], i) => { g.fillStyle = i === v.chosen ? 'rgba(47,91,216,.45)' : 'rgba(47,91,216,.2)'; const x1 = minuteX(Math.min(a, b)), x2 = minuteX(Math.max(a, b)); g.fillRect(x1 - 1, AREA.top, Math.max(2, x2 - x1 + 2), AREA.h); });
  const step = [1, 5, 10, 30, 60, 180].find((n) => n * wide >= 52);
  g.textAlign = 'center';
  for (let m = Math.ceil(v.from / step) * step; m <= v.to; m += step) { g.strokeStyle = '#d3d9e2'; g.beginPath(); g.moveTo(minuteX(m), AREA.top); g.lineTo(minuteX(m), AREA.top + AREA.h + 5); g.stroke(); }
  if (wide >= 5) for (let m = Math.ceil(v.from); m <= v.to; m++) { g.strokeStyle = '#9aa5b4'; g.beginPath(); g.moveTo(minuteX(m), AREA.top + AREA.h); g.lineTo(minuteX(m), AREA.top + AREA.h + 3); g.stroke(); }
  g.strokeStyle = '#d3202a'; g.beginPath(); g.moveTo(AREA.left, y(d.limit)); g.lineTo(AREA.left + AREA.w, y(d.limit)); g.stroke();
  g.strokeStyle = '#1c2430'; g.lineWidth = 1.3; g.beginPath();
  for (let m = Math.max(0, Math.floor(v.from) - 1); m <= Math.min(1439, Math.ceil(v.to) + 1); m++) g.lineTo(minuteX(m), y(d.values[m]));
  g.stroke(); g.lineWidth = 1;
  if (wide >= 5) for (let m = Math.max(0, Math.floor(v.from)); m <= Math.min(1439, v.to); m++) { g.fillStyle = '#1c2430'; g.beginPath(); g.arc(minuteX(m), y(d.values[m]), 2.5, 0, 7); g.fill(); }
  g.restore();
  g.fillStyle = '#5b6675'; g.textAlign = 'center';
  for (let m = Math.ceil(v.from / step) * step; m <= v.to; m += step) g.fillText(clock(m), Math.min(minuteX(m), c.width - 18), AREA.top + AREA.h + 17);
}
const minuteAt = (x) => Math.max(0, Math.min(1439, Math.round(view.latency.from + (x - AREA.left) / AREA.w * (view.latency.to - view.latency.from))));
function turnWheel(event) {
  const [x] = place(event), by = event.deltaY < 0 ? 1.25 : 0.8;
  if (event.target.id === 'chart') {
    const v = view.latency, wide = Math.max(30, Math.min(1440, (v.to - v.from) / by)), at = v.from + (x - AREA.left) / AREA.w * (v.to - v.from);
    v.from = Math.max(0, Math.min(1440 - wide, at - (at - v.from) / (v.to - v.from) * wide)); v.to = v.from + wide;
  } else return;
  event.preventDefault(); paint();
}
root.addEventListener('wheel', turnWheel, {passive: false});
function pressDrawing(event) {
  const [x] = place(event);
  if (event.target.id === 'chart') {
    const v = view.latency, m = minuteAt(x);
    v.drag = v.tool === 'Mark' ? {mark: [m, m]} : {x, from: v.from, to: v.to};
    v.pressed = true;
  } else return false;
  return true;
}
function moveDrawing(event) {
  const v = view[path()], c = document.getElementById('chart');
  if (!v?.drag || !c) return;
  const x = event.clientX - c.getBoundingClientRect().left;
  if (v.drag.mark) v.drag.mark[1] = minuteAt(x);
  else {
    const wide = v.drag.to - v.drag.from;
    v.from = Math.max(0, Math.min(1440 - wide, v.drag.from - (x - v.drag.x) / AREA.w * wide)); v.to = v.from + wide;
  }
  paint();
}
function releaseDrawing(event) {
  const v = view[path()];
  if (!v?.pressed || path() !== 'latency') return false;
  if (v.drag?.mark) {
    const [a, b] = v.drag.mark.sort((p, q) => p - q);
    if (a < b) { v.marks.push([a, b]); v.marks.sort((p, q) => p[0] - q[0]); v.chosen = -1; }
    else v.chosen = v.marks.findIndex(([p, q]) => p <= a && a <= q);  // a click without a drag chooses a mark
  }
  v.drag = v.pressed = null; draw();
  return true;
}

// ------------------------------------------------------------ what is drawn: a calendar, a map and scanned forms
const CAL = {left: 92, top: 26, w: 18, h: 40}, WEEK = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
function drawCalendar(c) {
  const g = c.getContext('2d'), v = view.maintenance;
  g.clearRect(0, 0, c.width, c.height);
  g.font = '12px "Noto Sans"'; g.textBaseline = 'middle';
  v.days.forEach((day, y) => {
    g.fillStyle = '#1c2430'; g.textAlign = 'left'; g.fillText(WEEK[y], 4, CAL.top + CAL.h * (y + 0.5));
    day.forEach((on, x) => { g.fillStyle = on ? '#2f5bd8' : y % 2 ? '#f4f6f9' : '#ffffff'; g.fillRect(CAL.left + x * CAL.w, CAL.top + y * CAL.h, CAL.w, CAL.h); });
  });
  for (let x = 0; x <= 48; x++) {
    g.strokeStyle = x % 6 ? x % 2 ? '#eceff4' : '#d3d9e2' : '#8894a5';
    g.beginPath(); g.moveTo(CAL.left + x * CAL.w + 0.5, CAL.top); g.lineTo(CAL.left + x * CAL.w + 0.5, CAL.top + 7 * CAL.h); g.stroke();
    if (x % 6 === 0) { g.fillStyle = '#5b6675'; g.textAlign = 'center'; g.fillText(String(x / 2).padStart(2, '0') + ':00', CAL.left + x * CAL.w, 12); }
  }
  g.strokeStyle = '#d3d9e2';
  for (let y = 0; y <= 7; y++) { g.beginPath(); g.moveTo(CAL.left, CAL.top + y * CAL.h + 0.5); g.lineTo(CAL.left + 48 * CAL.w, CAL.top + y * CAL.h + 0.5); g.stroke(); }
}
const LINK = {up: ['#7b8794', []], degraded: ['#e08a00', [9, 6]], down: ['#d3202a', []]};
const nodeAt = (x, y) => all.ws.network.nodes.find((n) => Math.abs(n.x - x) <= 44 && Math.abs(n.y - y) <= 17);
function linkAt(x, y) {  // the nearest line within 7 pixels
  let best = -1, near = 7;
  view.network.links.forEach((l, i) => {
    const [a, b] = [l.a, l.b].map((name) => all.ws.network.nodes.find((n) => n.name === name));
    const t = Math.max(0, Math.min(1, ((x - a.x) * (b.x - a.x) + (y - a.y) * (b.y - a.y)) / ((b.x - a.x) ** 2 + (b.y - a.y) ** 2)));
    const d = Math.hypot(a.x + t * (b.x - a.x) - x, a.y + t * (b.y - a.y) - y);
    if (d < near) [best, near] = [i, d];
  });
  return best;
}
function drawMap(c) {
  const g = c.getContext('2d'), v = view.network, at = (name) => all.ws.network.nodes.find((n) => n.name === name);
  g.clearRect(0, 0, c.width, c.height);
  const line = (x1, y1, x2, y2, state, wide) => { g.strokeStyle = LINK[state][0]; g.setLineDash(LINK[state][1]); g.lineWidth = wide; g.beginPath(); g.moveTo(x1, y1); g.lineTo(x2, y2); g.stroke(); g.setLineDash([]); };
  v.links.forEach((l, i) => {
    const a = at(l.a), b = at(l.b);
    if (i === v.chosen) { g.strokeStyle = '#a9c0fa'; g.lineWidth = 10; g.beginPath(); g.moveTo(a.x, a.y); g.lineTo(b.x, b.y); g.stroke(); }
    line(a.x, a.y, b.x, b.y, l.state, 2);
  });
  if (v.from && v.to) line(v.from.x, v.from.y, v.to.x, v.to.y, 'up', 2);
  g.textBaseline = 'middle'; g.textAlign = 'center'; g.font = '12px "Noto Sans"';
  for (const n of all.ws.network.nodes) {
    g.fillStyle = '#ffffff'; g.strokeStyle = '#33466a'; g.lineWidth = 1.5;
    g.beginPath(); g.roundRect(n.x - 44, n.y - 17, 88, 34, 6); g.fill(); g.stroke();
    g.fillStyle = '#1c2430'; g.fillText(n.name, n.x, n.y);
  }
  g.textAlign = 'left'; g.font = '12px "Noto Sans"';
  [['up', 'Up'], ['degraded', 'Degraded'], ['down', 'Down']].forEach(([state, label], i) => { line(12 + i * 120, 506, 46 + i * 120, 506, state, 2); g.fillStyle = '#1c2430'; g.fillText(label, 54 + i * 120, 506); });
}
function drawForm(c) {  // a filled-in paper form, as a scanner sees it
  const f = all.ws.requests.find((r) => r.id === drawer).form, g = c.getContext('2d'), roles = all.ws.roles.filter((r) => r.builtin).map((r) => r.name);
  g.fillStyle = '#e9e6dd'; g.fillRect(0, 0, c.width, c.height);
  g.save(); g.translate(c.width / 2, c.height / 2); g.rotate(f.tilt * Math.PI / 180); g.translate(-c.width / 2, -c.height / 2);
  g.fillStyle = '#fffefa'; g.fillRect(10, 10, c.width - 20, c.height - 20);
  g.fillStyle = '#333'; g.strokeStyle = '#777'; g.textBaseline = 'alphabetic'; g.font = 'bold 14px "Noto Sans"'; g.fillText('Request for access', 24, 36);
  g.font = '11px "Noto Sans"';
  const write = (text, x, y) => { g.fillStyle = '#1f3d9a'; g.font = 'italic 16px "DejaVu Serif"'; g.fillText(text, x, y); g.fillStyle = '#333'; g.font = '11px "Noto Sans"'; };
  const rule = (x1, x2, y) => { g.beginPath(); g.moveTo(x1, y); g.lineTo(x2, y); g.stroke(); };
  g.fillText('Account', 24, 64); rule(84, 190, 67); write(f.account, 88, 63); g.fillText('Days', 214, 64); rule(250, 320, 67); write(String(f.days), 256, 63);
  g.fillText('Role', 24, 92);
  roles.forEach((role, i) => {
    const x = 84 + (i % 3) * 92, y = 82 + Math.floor(i / 3) * 24;
    g.strokeRect(x, y, 12, 12); g.fillText(role, x + 18, y + 11);
    if (role === f.role) { g.strokeStyle = '#1f3d9a'; g.lineWidth = 2; g.beginPath(); g.moveTo(x - 2, y - 2); g.lineTo(x + 14, y + 14); g.moveTo(x + 14, y - 2); g.lineTo(x - 2, y + 14); g.stroke(); g.lineWidth = 1; g.strokeStyle = '#777'; }
  });
  g.fillText('Manager', 24, 158); rule(84, 200, 161); write(f.manager, 88, 157); g.fillText('Signature', 214, 158); rule(270, 366, 161);
  if (f.signed) {  // a scrawl of its own for each form
    g.strokeStyle = '#1f3d9a'; g.lineWidth = 1.6; g.beginPath(); g.moveTo(276, 152);
    for (let i = 0; i < 9; i++) g.quadraticCurveTo(278 + i * 9 + f.scrawl[i] / 3, 152 - f.scrawl[i], 285 + i * 9, 152 + f.scrawl[i] / 5);
    g.stroke(); g.lineWidth = 1;
  }
  g.restore();
}
function paint() {
  for (const [id, how] of [['calendar', drawCalendar], ['map', drawMap], ['form', drawForm], ['chart', drawChart]]) { const c = document.getElementById(id); if (c) how(c); }
}
const place = (event) => { const b = event.target.getBoundingClientRect(); return [event.clientX - b.left, event.clientY - b.top]; };
root.addEventListener('mousedown', (event) => {
  const [x, y] = place(event), v = view[path()];
  if (pressDrawing(event)) return event.preventDefault();
  if (event.target.id === 'calendar') {
    const col = Math.floor((x - CAL.left) / CAL.w), row = Math.floor((y - CAL.top) / CAL.h);
    if (col >= 0 && col < 48 && row >= 0 && row < 7) v.stroke = {row, col, set: v.days[row][col] ? 0 : 1, before: [...v.days[row]]};
  } else if (event.target.id === 'map') { v.pressed = true; v.from = nodeAt(x, y); v.to = null; v.chosen = v.from ? -1 : linkAt(x, y); }
  else return;
  event.preventDefault(); move(event);
});
function move(event) {
  const v = view[path()];
  moveDrawing(event);
  if (v?.stroke) {  // fills or clears from where the button went down to where the pointer is, in one row
    const c = document.getElementById('calendar'), col = Math.max(0, Math.min(47, Math.floor((event.clientX - c.getBoundingClientRect().left - CAL.left) / CAL.w))), s = v.stroke;
    v.days[s.row] = s.before.map((on, i) => i >= Math.min(s.col, col) && i <= Math.max(s.col, col) ? s.set : on);
    paint();
  } else if (v?.from) { const b = document.getElementById('map').getBoundingClientRect(); v.to = {x: event.clientX - b.left, y: event.clientY - b.top}; paint(); }
}
window.addEventListener('mousemove', move);
window.addEventListener('mouseup', (event) => {
  const v = view[path()];
  if (releaseDrawing(event)) return;
  if (v?.stroke) { v.stroke = null; paint(); }
  else if (v?.pressed) {  // only after a press on the map: drawing the page again would swallow the click on a button
    const to = v.from && v.to && nodeAt(v.to.x, v.to.y);
    if (to && to !== v.from && !v.links.some((l) => [l.a, l.b].includes(to.name) && [l.a, l.b].includes(v.from.name))) v.links.push({a: v.from.name, b: to.name, state: 'up'});
    v.from = v.to = null; v.pressed = false; draw();
  }
});

const dialogs = {
  suspend() {
    return `<div class="dialog small" role="dialog" aria-label="Suspend accounts"><h1>Suspend ${view.users.chosen.size} accounts</h1>${said(true)}
      ${field('Reason', text('suspend.reason', view.suspend.reason, 'Reason', 20))}
      <div class="foot">${button('close', 'Cancel')}${button('suspend', 'Suspend', 'class="main"')}</div></div>`;
  },
  settings() {
    const d = view.settings, v = d.values;
    const n = (k, l) => text('settings.values.' + k, v[k], l, 8);
    const tabs = {
      General: () => field('Display name', text('settings.values.display_name', v.display_name, 'Display name')) + field('Support e-mail', text('settings.values.support_email', v.support_email, 'Support e-mail')) +
        field('Default site', `<select data-edit="settings.values.default_site" aria-label="Default site">${options(all.sites, v.default_site)}</select>`) +
        field('Week begins on', `<select data-edit="settings.values.week_start" aria-label="Week begins on">${options(['Monday', 'Saturday', 'Sunday'], v.week_start)}</select>`),
      Security: () => field('Session timeout, minutes', n('session_minutes', 'Session timeout')) + field('Minimum password length', n('password_length', 'Minimum password length')) +
        field('Two-step sign-in', `<select data-edit="settings.values.mfa" aria-label="Two-step sign-in">${options(['Optional', 'Required for administrators', 'Required for everyone'], v.mfa)}</select>`) +
        field('Grace period, days', n('mfa_grace_days', 'Grace period')) +
        field('Allowed networks, one on each line', `<textarea data-edit="settings.values.networks" aria-label="Allowed networks" rows="7" cols="32" spellcheck="false">${esc(v.networks)}</textarea>`, true),
      Notifications: () => field('Send alerts to', text('settings.values.alert_channel', v.alert_channel, 'Send alerts to')) +
        field('Alerts', Object.entries({alert_signin: 'Failed sign-ins', alert_roles: 'Role changes', alert_exports: 'Exports', alert_webhooks: 'Webhook failures', alert_budget: 'Budget limits'})
          .map(([k, l]) => tick('settings.values.' + k, v[k], l)).join('<br>'), true) +
        field('Digest', `<select data-edit="settings.values.digest" aria-label="Digest">${options(['Never', 'Daily', 'Weekly'], v.digest)}</select>`),
      Retention: () => field('Audit events, days', n('audit_days', 'Audit events')) + field('Service logs, days', n('log_days', 'Service logs')) + field('Snapshots, days', n('snapshot_days', 'Snapshots')) +
        field('Legal hold', tick('settings.values.legal_hold', v.legal_hold, 'On')),
    };
    return `<div class="dialog" role="dialog" aria-label="Settings"><h1>Settings</h1>${said(true)}<div class="tabs" role="tablist">${Object.keys(tabs).map((t) => button('tab:' + t, t, `role="tab" class="${d.tab === t ? 'on' : ''}"`)).join('')}</div>
      <div style="min-height: 300px">${tabs[d.tab]()}</div>
      <div class="foot">${button('load-settings', 'Load current settings')}<span style="flex:1"></span>${button('close', 'Cancel')}${button('save-settings', 'Save settings', 'class="main"')}</div></div>`;
  },
};

function requestDrawer() {
  const r = all.ws.requests.find((x) => x.id === drawer), u = all.ws.users.find((x) => x.id === r.user);
  return `<div class="drawer" role="dialog" aria-label="Request ${r.number}"><h1>Request ${r.number}</h1>${said(true)}
    ${field('Account', esc(u.name) + ', ' + u.number)}${field('Department', u.department)}${field('Site', u.site)}${field('Two-step sign-in', u.mfa ? 'On' : 'Off')}${field('Role', r.role)}
    ${field('For', r.days + ' days')}<canvas id="form" width="386" height="180" role="img" aria-label="Scan of the form"></canvas>${field('Asked on', r.day)}${field('Status', `<span class="tag ${r.status}">${say(r.status)}</span> ${r.code}`)}
    ${field('Reason code', `<select data-edit="decide.code" aria-label="Reason code">${options(all.codes, view.decide.code, 'Choose')}</select>`)}
    <div class="foot">${button('close', 'Close')}${r.status === 'pending' ? button('reject', 'Reject') + button('approve', 'Approve', 'class="main"') : button('reopen', 'Reopen')}</div></div>`;
}

function signIn() {
  const d = view.sign ||= {user: '', password: ''};
  return `<div class="sign"><h1>Orbit Console</h1>${said()}${field('User name', text('sign.user', d.user, 'User name', 30))}${field('Password', text('sign.password', d.password, 'Password', 30, 'password'))}
    ${button('sign-in', 'Sign in', 'class="main"')}</div>`;
}

function draw() {
  const active = document.activeElement, key = active?.dataset?.edit || active?.dataset?.do, from = active?.selectionStart, to = active?.selectionEnd;
  const tops = [...document.querySelectorAll('main, .dialog, .drawer, textarea')].map((e) => [e.className || e.tagName, e.scrollTop]);
  if (!all.signed_in) root.innerHTML = signIn();
  else if (!all.ws) {
    root.innerHTML = `<div class="sign"><h1>Choose a workspace</h1>${all.workspaces.map(([n, t]) => button('workspace:' + n, `<b>${esc(n)}</b><br>${esc(t)}`, 'style="text-align:left"')).join('')}</div>`;
  } else {
    const [first, second] = path().split('/'), one = {users: 'user', roles: 'role', policies: 'policy', webhooks: 'webhook'}[first];
    const link = (to, label) => button('go:' + to, label, `class="${first === to ? 'on' : ''}"`);
    const group = (id, label, items) => button('menu:' + id, `${open_[id] ? '▾' : '▸'} ${label}`) + (open_[id] ? `<div class="inner">${items.map(([t, l]) => link(t, l)).join('')}</div>` : '');
    root.innerHTML = `<div class="shell"><nav><div class="logo">Orbit Console</div>${link('overview', 'Overview')}
      ${group('identity', 'Identity', [['users', 'Accounts'], ['roles', 'Roles'], ['requests', 'Access requests']])}
      ${group('governance', 'Governance', [['policies', 'Policies'], ['audit', 'Audit log'], ['exports', 'Audit exports']])}
      ${group('operations', 'Operations', [['maintenance', 'Maintenance windows'], ['network', 'Network map'], ['latency', 'Latency']])}
      ${group('integrations', 'Integrations', [['webhooks', 'Webhooks']])}${button('settings', 'Settings')}</nav>
      <div class="page"><header><span class="space">${esc(all.ws.name)}</span>${button('switch', 'Switch workspace')}<span class="grow"></span><span>${esc(all.person)}</span>${button('sign-out', 'Sign out')}</header>
      <main>${second && one ? pages[one](second) : (pages[first] || pages.overview)()}</main></div></div>
      ${drawer ? requestDrawer() : ''}${dialog ? `<div class="veil">${dialogs[dialog]()}</div>` : ''}`;
  }
  for (const [name, top] of tops) for (const e of document.querySelectorAll('main, .dialog, .drawer, textarea')) if ((e.className || e.tagName) === name) e.scrollTop = top;
  paint();
  if (key) {
    const again = [...document.querySelectorAll('[data-edit], [data-do]')].find((e) => (e.dataset.edit || e.dataset.do) === key);
    again?.focus({preventScroll: true});
    if (again && from != null && again.setSelectionRange && /text|password|search/.test(again.type)) again.setSelectionRange(from, to);
  }
}

// ------------------------------------------------------------ what buttons do
function freshSettings() {
  const s = all.ws.settings;
  view.settings = {tab: view.settings?.tab || 'General', version: s.version, values: {...s.values, networks: s.values.networks.join('\n')}};
}
const toggle = (set, item) => set.has(item) ? set.delete(item) : set.add(item);
const on = {
  unnote() { note = null; },
  go(to) { if (!to.includes('/')) delete view[{users: 'user', roles: 'role', policies: 'policy', webhooks: 'webhook'}[to]]; go(to); },
  menu(id) { open_[id] = !open_[id]; },
  close() { dialog = null; drawer = null; note = null; },
  page(p) { view[path()].page = Number(p); },
  sort(k) { const v = view.users; v.up = v.sort === k ? !v.up : true; v.sort = k; v.page = 1; },
  choose(id) { toggle(view.users.chosen, id); },
  'choose-page'() { const v = view.users, every = v.shown.every((i) => v.chosen.has(i)); v.shown.forEach((i) => every ? v.chosen.delete(i) : v.chosen.add(i)); },
  unselect() { view.users.chosen.clear(); },
  'ask-suspend'() { view.suspend = {reason: ''}; note = null; dialog = 'suspend'; },
  async suspend() { if (await act('suspend', {ids: [...view.users.chosen], reason: view.suspend.reason.trim()})) { view.users.chosen.clear(); dialog = null; } },
  async restore() { if (await act('restore', {ids: [...view.users.chosen]})) view.users.chosen.clear(); },
  'drop-role'(r) { view.user.roles = view.user.roles.filter((x) => x !== r); },
  'add-role'() { view.user.roles.push(view.user.add); view.user.add = ''; },
  async 'save-user'() { const d = view.user; if (await act('save_user', {id: d.id, roles: d.roles, site: d.site})) view.user = null; },
  fold(g) { toggle(view.role.open, g); },
  turn(k) { const p = view.role.permissions, next = {undefined: 'allow', allow: 'deny'}[p[k]]; if (next) p[k] = next; else delete p[k]; },
  async 'save-role'() {
    const d = view.role;
    if (await act('save_role', {id: d.id === 'new' ? '' : d.id, name: d.name, description: d.description, base: d.base, permissions: d.permissions})) { const n = note; view.role = null; go('roles'); note = n; }
  },
  async 'delete-role'(id) { await act('delete_role', {id}); },
  open(id) { drawer = id; note = null; view.decide = {code: ''}; },
  async approve() { await act('decide', {id: drawer, decision: 'approved'}); },
  async reject() { await act('decide', {id: drawer, decision: 'rejected', code: view.decide.code}); },
  async reopen() { await act('decide', {id: drawer, decision: 'pending'}); },
  async 'check-policy'() { const d = view.policy; await act('save_policy', {id: d.id, text: d.text, comment: '', only_check: true}); },
  async 'save-policy'() { const d = view.policy; await act('save_policy', {id: d.id, text: d.text, comment: d.comment}); },
  'export-type'(t) { toggle(view.exports.types, t); },
  async 'start-export'() {
    const d = view.exports;
    await act('start_export', {start: d.start, end: d.end, types: [...d.types], format: d.format === 'JSON bundle' ? 'bundle' : 'csv', addresses: d.addresses, redact: d.redact, reason: d.reason.trim()});
  },
  'undo-maintenance'() { view.maintenance.days = null; },
  async 'save-maintenance'() { const v = view.maintenance; if (await act('save_maintenance', {service: v.service, days: v.days.map((d) => d.join(''))})) v.days = null; },
  'chart-tool'(t) { view.latency.tool = t; },
  'whole-day'() { Object.assign(view.latency, {from: 0, to: 1440}); },
  'remove-mark'() { const v = view.latency; v.marks.splice(v.chosen, 1); v.chosen = -1; },
  'undo-latency'() { view.latency = null; },
  async 'save-latency'() { const v = view.latency; if (await act('save_marks', {marks: v.marks})) v.marks = structuredClone(all.ws.latency.marks); },
  'undo-network'() { view.network = null; },
  'remove-link'() { const v = view.network; v.links.splice(v.chosen, 1); v.chosen = -1; },
  async 'save-network'() { if (await act('save_network', {links: view.network.links})) view.network = null; },
  'hook-event'(e) { toggle(view.webhook.events, e); },
  async 'save-webhook'() {
    const d = view.webhook, isNew = d.id === 'new';
    const body = {id: isNew ? '' : d.id, name: d.name, url: d.url, events: [...d.events], algorithm: d.algorithm, secret: d.secret, header: d.header, enabled: d.enabled};
    if (await act('save_webhook', body)) { const n = note; view.webhook = null; if (isNew) go('webhooks/' + all.ws.webhooks.at(-1).id); note = n; }
  },
  async 'test-webhook'() { await act('test_webhook', {id: view.webhook.id}); },
  async 'delete-webhook'(id) { await act('delete_webhook', {id}); },
  settings() { view.settings = null; freshSettings(); note = null; dialog = 'settings'; },
  tab(t) { view.settings.tab = t; },
  async 'load-settings'() { await load(); freshSettings(); note = {kind: 'ok', text: 'The current settings are loaded.'}; },
  async 'save-settings'() {
    const d = view.settings;
    if (await act('save_settings', {version: d.version, values: {...d.values, networks: d.values.networks.split('\n')}})) { freshSettings(); }
  },
  async 'sign-in'() { const d = view.sign; if (await api('sign-in', {user: d.user.trim(), password: d.password})) { view.sign = null; } await load(); },
  async 'sign-out'() { await api('sign-out'); await load(); Object.keys(view).forEach((k) => delete view[k]); go('overview'); },
  async workspace(name) { await api('workspace', {name}); await load(); },
  async switch() { await api('workspace', {name: ''}); await load(); Object.keys(view).forEach((k) => delete view[k]); go('overview'); },
};

root.addEventListener('click', async (event) => {
  const target = event.target.closest('[data-do]');
  if (!target || target.disabled) return;
  const [name, ...rest] = target.dataset.do.split(':');
  await on[name](rest.join(':'));
  draw();
});
root.addEventListener('input', (event) => {
  const key = event.target.dataset.edit;
  if (!key) return;
  const steps = key.split('.'), last = steps.pop(), holder = steps.reduce((o, k) => o[k], view);
  holder[last] = event.target.type === 'checkbox' ? event.target.checked : event.target.value;
  if (key === 'maintenance.service') view.maintenance.days = null;
  if (['users', 'requests', 'audit'].includes(steps[0])) { holder.page = 1; draw(); }
  else if (event.target.tagName === 'SELECT') draw();
});
root.addEventListener('keydown', (event) => {
  if (event.key === 'Enter' && event.target.dataset.edit?.startsWith('sign.')) root.querySelector('[data-do=sign-in]').click();
  if (event.key === 'Escape' && (dialog || drawer)) { on.close(); draw(); }
});
load().then(draw);
