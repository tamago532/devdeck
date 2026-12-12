// devdeck - SPDX-License-Identifier: GPL-3.0-or-later
'use strict';

const $ = (id) => document.getElementById(id);
// Decided once: a narrow PC window still has a keyboard, so width alone doesn't make a phone.
const PHONE = matchMedia('(hover: none) and (pointer: coarse)').matches
  || (navigator.maxTouchPoints > 0 && window.innerWidth < 768);
const isPhone = () => PHONE;
const AGENT_LABEL = { claude: 'Claude Code', codex: 'Codex', agy: 'Antigravity', opencode: 'opencode' };
// Mac Chrome ignores ui-monospace and often lacks its default fixed-width font, so name Menlo/Monaco too.
const FONT = 'ui-monospace, Menlo, Monaco, "Cascadia Mono", Consolas, "Noto Sans Mono CJK JP", "Noto Sans Mono CJK SC", "Hiragino Sans", "PingFang SC", "Noto Color Emoji", monospace';
const TAB_KEY = 'devdeck.tabs';
const HOME_TAB = '_home';
const SWIPE_STEP = 28; // px of finger travel per wheel notch
const MAX_IMAGE = 25 * 1024 * 1024;

let projects = [];
let homeStatus = 'stopped';
let apps = null; // null until the deployer has answered once
let serverStatus = null;
const appBusy = new Map(); // app name -> i18n key of what is being done to it
const sessions = new Map(); // tab name -> Session (one per open tab)
let activeName = null;

const tabTitle = (name) => (name === HOME_TAB ? t('home_terminal') : name);

function storedTabs() {
  try { return JSON.parse(localStorage.getItem(TAB_KEY)) || []; } catch { return []; }
}

function rememberTabs() {
  if (isPhone()) return;
  try { localStorage.setItem(TAB_KEY, JSON.stringify([...sessions.keys()])); } catch { /* optional */ }
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    ...options,
    headers: options.body ? { 'Content-Type': 'application/json' } : undefined,
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(errorText(body));
  return body;
}

function post(path, data = {}) {
  return api(path, { method: 'POST', body: JSON.stringify(data) });
}

let toastTimer;
function toast(message) {
  const el = $('toast');
  el.textContent = message;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 4000);
}

function updateConnBanner() {
  const message = sessions.get(activeName)?.connMessage;
  $('conn').hidden = !message;
  $('conn').textContent = message ? t(message) : '';
}

// tmux hands a mouse selection over with OSC 52. Write only: a program must never read the owner's clipboard.
function copyFromTerminal(data) {
  const base64 = data.slice(data.indexOf(';') + 1);
  if (!base64 || base64 === '?') return true;
  try {
    const text = new TextDecoder().decode(Uint8Array.from(atob(base64), (c) => c.charCodeAt(0)));
    navigator.clipboard.writeText(text).then(() => toast(t('copied')), () => toast(t('copy_failed')));
  } catch {
    toast(t('copy_failed'));
  }
  return true;
}

let lastOpened = { url: '', at: 0 };
function openUrl(uri) {
  if (!/^https?:\/\//i.test(uri)) return;
  lastOpened = { url: uri.replace(/\/$/, ''), at: Date.now() };
  window.open(uri, '_blank', 'noopener,noreferrer');
}

function justOpened(url) {
  return url.replace(/\/$/, '') === lastOpened.url && Date.now() - lastOpened.at < 5000;
}

// You clicked a link in an agent's screen (xdg-open in devbox). A browser blocks tabs a page opens by itself,
// so show the link and open it on a click.
function offerLink(url) {
  if (typeof url !== 'string' || !/^https?:\/\//i.test(url)) return;
  if (justOpened(url)) return; // the click already opened it as a link in the terminal
  $('open-url').textContent = url;
  $('open-link').hidden = false;
}

class Session {
  constructor(name) {
    this.name = name;
    this.el = document.createElement('div');
    this.el.className = 'term';
    $('terms').append(this.el);

    this.term = new Terminal({
      fontFamily: FONT,
      fontSize: isPhone() ? 12 : 14,
      cursorBlink: false,
      scrollback: 0, // tmux holds the history
      allowProposedApi: true,
      disableStdin: isPhone(),
      theme: { background: '#0b0b0f', foreground: '#e4e4e7' },
      linkHandler: { activate: (_event, uri) => openUrl(uri) }, // links the CLI marks up itself
    });
    this.fit = new FitAddon.FitAddon();
    this.term.loadAddon(this.fit);
    this.term.loadAddon(new Unicode11Addon.Unicode11Addon());
    this.term.unicode.activeVersion = '11';
    this.term.parser.registerOscHandler(52, copyFromTerminal);
    this.term.loadAddon(new WebLinksAddon.WebLinksAddon((_event, uri) => openUrl(uri)));
    this.opened = false;
    this.closed = false;
    this.retry = 0;
    this.connMessage = null;

    this.term.onData((data) => this.send(data));
    this.term.onBinary((data) => this.send(Uint8Array.from(data, (c) => c.charCodeAt(0))));
    this.term.onResize(({ cols, rows }) => this.sendResize(cols, rows));
    this.term.onSelectionChange(() => {
      const text = this.term.getSelection();
      if (text) navigator.clipboard?.writeText(text).catch(() => {});
    });
    this.term.attachCustomKeyEventHandler((e) => this.handleKey(e));
    this.resizeObserver = new ResizeObserver(() => this.scheduleFit());
    this.resizeObserver.observe(this.el);
    if (isPhone()) this.addTouchScroll();
  }

  handleKey(e) {
    if (e.type !== 'keydown') return true;
    if (e.altKey && /^[1-9]$/.test(e.key)) {
      const name = [...sessions.keys()][Number(e.key) - 1];
      if (name) location.hash = projectHash(name);
      return false;
    }
    if (e.ctrlKey && !e.altKey && e.key.toLowerCase() === 'v') return false; // browser paste
    if (e.ctrlKey && e.key.toLowerCase() === 'c' && this.term.hasSelection()) {
      navigator.clipboard?.writeText(this.term.getSelection()).catch(() => {});
      this.term.clearSelection();
      return false;
    }
    if (e.shiftKey && e.key === 'Enter') {
      this.send('\x1b[200~\n\x1b[201~'); // a pasted line break: none of the CLIs reads it as "submit"
      return false;
    }
    return true;
  }

  addTouchScroll() {
    let lastY = 0;
    let travel = 0;
    this.el.addEventListener('touchstart', (e) => {
      lastY = e.touches[0].clientY;
      travel = 0;
      e.stopPropagation();
    }, { capture: true, passive: true });
    this.el.addEventListener('touchmove', (e) => {
      const y = e.touches[0].clientY;
      travel += y - lastY;
      lastY = y;
      while (Math.abs(travel) >= SWIPE_STEP) {
        this.send(travel > 0 ? '\x1b[<64;1;1M' : '\x1b[<65;1;1M'); // tmux reads these as the mouse wheel
        travel -= Math.sign(travel) * SWIPE_STEP;
      }
      e.preventDefault();
      e.stopPropagation();
    }, { capture: true, passive: false });
  }

  show() {
    this.el.classList.add('active');
    if (!this.opened) {
      this.term.open(this.el);
      if (isPhone()) {
        this.term.textarea.readOnly = true; // the keyboard belongs to the input box
        this.term.textarea.inputMode = 'none';
      }
      this.opened = true;
      this.fitIfVisible();
      this.connect();
    } else {
      this.fitIfVisible();
      this.sendResize(this.term.cols, this.term.rows);
      if (!this.ws || this.ws.readyState > WebSocket.OPEN) this.connect();
    }
    if (!isPhone()) this.term.focus();
  }

  hide() {
    this.el.classList.remove('active');
  }

  scheduleFit() {
    clearTimeout(this.fitTimer);
    this.fitTimer = setTimeout(() => {
      if (this.el.classList.contains('active') && this.opened) this.fitIfVisible();
    }, 80);
  }

  fitIfVisible() {
    if (this.el.clientWidth >= 100 && this.el.clientHeight >= 40) this.fit.fit();
  }

  connect() {
    clearTimeout(this.retryTimer);
    if (this.closed) return;
    const query = `cols=${this.term.cols}&rows=${this.term.rows}`;
    const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/${encodeURIComponent(this.name)}?${query}`);
    ws.binaryType = 'arraybuffer';
    this.ws = ws;
    ws.onopen = () => {
      this.retry = 0;
      this.term.reset(); // tmux redraws the whole screen on attach
      this.setConn(null);
      this.sendResize(this.term.cols, this.term.rows);
    };
    ws.onmessage = (e) => {
      if (typeof e.data === 'string') this.onControl(e.data);
      else this.term.write(new Uint8Array(e.data));
    };
    ws.onclose = (e) => this.onClose(e);
  }

  onControl(text) {
    let message;
    try { message = JSON.parse(text); } catch { return; }
    if (message.type === 'open') offerLink(message.url);
  }

  onClose(e) {
    if (this.closed || e.target !== this.ws) return;
    if (e.code === 4000) {
      toast(t('session_ended', { name: tabTitle(this.name) }));
      closeTab(this.name);
      return;
    }
    if (e.code === 4404 || e.code === 4409) {
      closeTab(this.name);
      refresh();
      return;
    }
    this.setConn('reconnecting');
    this.retry = Math.min(this.retry + 1, 5);
    this.retryTimer = setTimeout(() => this.connect(), this.retry * 1000);
  }

  setConn(message) {
    this.connMessage = message;
    if (activeName === this.name) updateConnBanner();
  }

  send(data) {
    if (this.ws?.readyState !== WebSocket.OPEN) return;
    this.ws.send(typeof data === 'string' ? new TextEncoder().encode(data) : data);
  }

  sendResize(cols, rows) {
    if (this.ws?.readyState === WebSocket.OPEN && this.el.classList.contains('active')) {
      this.ws.send(JSON.stringify({ type: 'resize', cols, rows }));
    }
  }

  dispose() {
    this.closed = true;
    clearTimeout(this.retryTimer);
    this.resizeObserver.disconnect();
    this.ws?.close();
    this.term.dispose();
    this.el.remove();
  }
}

function projectHash(name) {
  return `#/p/${encodeURIComponent(name)}`;
}

function homeView() {
  return location.hash === '#/apps' ? 'apps' : 'projects';
}

function currentRoute() {
  const match = location.hash.match(/^#\/p\/(.+)$/);
  return match ? decodeURIComponent(match[1]) : null;
}

function find(name) {
  if (name === HOME_TAB) return { name, agent: 'shell', status: homeStatus };
  return projects.find((p) => p.name === name);
}

function chooseAgent(name) {
  const dialog = $('chooser');
  $('chooser-title').textContent = name;
  dialog.returnValue = '';
  return new Promise((resolve) => {
    dialog.addEventListener('close', () => resolve(dialog.returnValue), { once: true });
    dialog.showModal();
  });
}

function closeTab(name) {
  const session = sessions.get(name);
  if (!session) return;
  const order = [...sessions.keys()];
  const index = order.indexOf(name);
  session.dispose();
  sessions.delete(name);
  rememberTabs();
  if (activeName === name) {
    const next = isPhone() ? null : order[index + 1] || order[index - 1];
    location.hash = next ? projectHash(next) : '#/';
  }
  renderTabs();
}

async function route() {
  const name = currentRoute();
  if (!name) {
    showHome();
    return;
  }
  await refresh();
  const project = find(name);
  if (!project) {
    toast(t('not_found', { name }));
    location.hash = '#/';
    return;
  }
  if (!project.agent) {
    const agent = await chooseAgent(name);
    if (!agent) {
      location.hash = '#/';
      return;
    }
    try {
      await post(`/api/projects/${encodeURIComponent(name)}/agent`, { agent, lang: currentLang() });
      project.agent = agent;
    } catch (err) {
      toast(err.message);
      location.hash = '#/';
      return;
    }
  }
  showProject(name);
}

function showHome() {
  sessions.get(activeName)?.hide();
  if (isPhone() && activeName) {
    // A phone keeps one terminal at a time, and the AI goes on running in tmux.
    sessions.get(activeName)?.dispose();
    sessions.delete(activeName);
  }
  activeName = null;
  document.body.classList.remove('in-term');
  const view = homeView();
  $('home').dataset.view = view;
  for (const button of $('home-nav').querySelectorAll('button[data-hash]')) {
    button.setAttribute('aria-selected', button.dataset.hash === (view === 'apps' ? '#/apps' : '#/'));
  }
  updateConnBanner();
  renderTabs();
  refresh();
  if (view === 'apps') refreshApps();
}

function showProject(name) {
  if (activeName && activeName !== name) sessions.get(activeName)?.hide();
  if (isPhone() && activeName && activeName !== name) {
    sessions.get(activeName)?.dispose();
    sessions.delete(activeName);
  }
  activeName = name;
  document.body.classList.add('in-term');
  if (!sessions.has(name)) sessions.set(name, new Session(name));
  rememberTabs();
  sessions.get(name).show();
  updateConnBanner();
  renderTabs();
}

function statusLabel(status) {
  return t(`status_${status}`);
}

function renderTabs() {
  $('home-tab').setAttribute('aria-selected', activeName === null);
  $('pc-text').hidden = activeName === null;
  $('pc-attach').hidden = activeName === null;
  const box = $('tabs');
  box.replaceChildren(...[...sessions.keys()].map((name) => {
    const project = find(name);
    const tab = document.createElement('button');
    tab.className = 'tab';
    tab.type = 'button';
    tab.setAttribute('role', 'tab');
    tab.setAttribute('aria-selected', name === activeName);
    tab.addEventListener('click', () => { location.hash = projectHash(name); });

    const dot = document.createElement('span');
    dot.className = `dot ${project?.status || ''}`;
    const label = document.createElement('span');
    label.className = 'label';
    label.textContent = tabTitle(name);
    const close = document.createElement('span');
    close.className = 'close';
    close.textContent = '×';
    close.title = t('close_tab_hint');
    close.setAttribute('role', 'button');
    close.setAttribute('aria-label', t('close_tab', { name: tabTitle(name) }));
    close.addEventListener('click', (e) => {
      e.stopPropagation();
      closeTab(name);
    });
    tab.append(dot, label, close);
    return tab;
  }));

  const project = find(activeName);
  $('phone-title').textContent = activeName ? tabTitle(activeName) : '';
  $('phone-status').textContent = project && activeName !== HOME_TAB ? statusLabel(project.status) : '';
  $('phone-status').className = `status ${project?.status || ''}`;
}

function button(label, onClick, className = '') {
  const el = document.createElement('button');
  el.type = 'button';
  el.textContent = label;
  if (className) el.className = className;
  el.addEventListener('click', onClick);
  return el;
}

function renderProjects() {
  $('empty').hidden = projects.length > 0;
  $('projects').replaceChildren(...projects.map((project) => {
    const item = document.createElement('li');
    item.className = 'project';

    const open = document.createElement('button');
    open.className = 'open';
    open.type = 'button';
    open.addEventListener('click', () => { location.hash = projectHash(project.name); });
    const dot = document.createElement('span');
    dot.className = `dot ${project.status}`;
    const name = document.createElement('span');
    name.className = 'name';
    name.textContent = project.name;
    const agent = document.createElement('span');
    agent.className = 'agent';
    agent.textContent = AGENT_LABEL[project.agent] || t('no_agent');
    const status = document.createElement('span');
    status.className = `status ${project.status}`;
    status.textContent = statusLabel(project.status);
    open.append(dot, name, agent, status);
    item.append(open);

    if (project.status !== 'stopped') {
      const stop = button(t('stop'), () => stopProject(project.name));
      stop.setAttribute('aria-label', t('stop_ai_of', { name: project.name }));
      item.append(stop);
    }
    const remove = button(t('delete'), () => deleteProject(project.name), 'remove');
    remove.setAttribute('aria-label', t('delete_named', { name: project.name }));
    item.append(remove);
    return item;
  }));
}

function renderSetup() {
  const box = $('setup-note');
  if (!serverStatus) return;
  const missing = Object.entries(serverStatus.agents).filter(([, ok]) => !ok).map(([a]) => AGENT_LABEL[a]);
  const setup = serverStatus.setup || {};
  let message = '';
  if (setup.state === 'running') message = t('setup_running', { step: setup.step || '' });
  else if (setup.state === 'failed') message = t('setup_failed', { step: setup.step || '' });
  else if (missing.length) message = t('agents_missing', { names: missing.join(', ') });
  if (!serverStatus.github) message = [message, t('github_login_needed')].filter(Boolean).join('\n');
  box.textContent = message;
  box.hidden = !message;
  box.className = setup.state === 'failed' ? 'note error' : 'note';
  $('create').querySelector('button[type="submit"]').disabled = !serverStatus.github;
  for (const input of document.querySelectorAll('input[name="agent"]')) {
    input.parentElement.classList.toggle('missing', !serverStatus.agents[input.value]);
  }
  $('apps-nav').hidden = !serverStatus.deployer;
}

function confirmDialog(text, okLabel, danger = true) {
  const dialog = $('confirm');
  $('confirm-text').textContent = text;
  $('confirm-ok').textContent = okLabel;
  $('confirm-ok').className = danger ? 'danger' : 'primary';
  dialog.returnValue = '';
  return new Promise((resolve) => {
    dialog.addEventListener('close', () => resolve(dialog.returnValue === 'yes'), { once: true });
    dialog.showModal();
  });
}

async function stopProject(name) {
  if (!await confirmDialog(t('stop_confirm', { name }), t('stop_do'))) return;
  closeTab(name);
  try {
    await post(`/api/projects/${encodeURIComponent(name)}/stop`);
  } catch (err) {
    toast(err.message);
  }
  refresh();
}

// Something that can't be undone: the owner types the name before the button wakes up.
function removeDialog({ title, text, notes, name }) {
  const dialog = $('remove');
  const input = $('remove-name');
  $('remove-title').textContent = title;
  $('remove-text').textContent = text;
  $('remove-notes').replaceChildren(...notes.map(([message, warn]) => {
    const li = document.createElement('li');
    li.textContent = message;
    if (warn) li.className = 'warn';
    return li;
  }));
  $('remove-label').textContent = t('type_to_confirm', { name });
  input.value = '';
  $('remove-ok').disabled = true;
  input.oninput = () => { $('remove-ok').disabled = input.value !== name; };
  dialog.returnValue = '';
  return new Promise((resolve) => {
    dialog.addEventListener('close', () => resolve(dialog.returnValue === 'yes' && input.value === name), { once: true });
    dialog.showModal();
    if (!isPhone()) input.focus();
  });
}

async function deleteProject(name) {
  const path = `/api/projects/${encodeURIComponent(name)}`;
  let check;
  toast(t('checking'));
  try {
    check = await api(`${path}/delete-check`);
  } catch (err) {
    toast(err.message);
    return;
  }
  if (check.deployed.length) {
    const text = t('delete_deployed', { name, apps: check.deployed.join(', ') });
    if (await confirmDialog(text, t('open_apps'), false)) location.hash = '#/apps';
    return;
  }
  const notes = [];
  if (check.uncommitted) notes.push([t('note_uncommitted', { n: check.uncommitted }), true]);
  if (check.unpushed && check.github) notes.push([t('note_unpushed', { n: check.unpushed }), true]);
  notes.push(check.github ? [t('note_github_kept', { url: check.github })] : [t('note_no_github'), true]);
  notes.push([t('note_knowledge_kept')]);
  const ok = await removeDialog({
    title: t('delete_named', { name }),
    text: t('delete_project_text', { name }),
    notes,
    name,
  });
  if (!ok) return;
  closeTab(name);
  toast(t('deleting', { name }));
  try {
    await post(`${path}/delete`, { confirm: name });
    toast(t('deleted', { name }));
  } catch (err) {
    toast(err.message);
  }
  refresh();
}

async function refreshApps() {
  try {
    apps = (await api('/api/apps')).apps;
    renderApps();
  } catch (err) {
    renderApps(err.message);
  }
}

function renderApps(error) {
  const note = $('apps-note');
  note.className = error ? 'error' : '';
  if (error) note.textContent = error;
  else if (apps === null) note.textContent = t('loading');
  else if (!apps.length) note.textContent = t('no_apps');
  else note.textContent = t('apps_hint');
  $('apps').replaceChildren(...(apps || []).map((app) => {
    const item = document.createElement('li');
    item.className = 'app';
    const busy = appBusy.get(app.name);

    const info = document.createElement('div');
    info.className = 'info';
    const title = document.createElement('div');
    title.className = 'title';
    const dot = document.createElement('span');
    dot.className = `dot ${app.status}`;
    const link = document.createElement('a');
    link.href = app.url;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.textContent = app.name;
    const status = document.createElement('span');
    status.className = `status ${app.status}`;
    status.textContent = busy ? t(busy) : t(`app_${app.status}`);
    title.append(dot, link, status);
    const meta = document.createElement('div');
    meta.className = 'meta';
    const exposure = document.createElement('span');
    exposure.className = app.public || app.pending ? 'public' : '';
    exposure.textContent = app.public ? t('exposure_public') : app.pending ? t('exposure_pending') : t('exposure_tailnet');
    meta.append(`${t('project')}: ${app.project || '?'} · `, exposure);
    info.append(title, meta);

    const actions = document.createElement('div');
    actions.className = 'actions';
    const running = app.status === 'running';
    const toggle = button(running ? t('stop') : t('start'), () => appAction(app, running ? 'stop' : 'start'));
    const remove = button(t('delete'), () => removeApp(app), 'remove');
    toggle.disabled = remove.disabled = Boolean(busy);
    actions.append(toggle, remove);

    item.append(info, actions);
    return item;
  }));
}

async function appAction(app, action, body = {}) {
  appBusy.set(app.name, `busy_${action}`);
  renderApps();
  try {
    await post(`/api/apps/${encodeURIComponent(app.name)}/${action}`, body);
    return true;
  } catch (err) {
    toast(err.message);
    return false;
  } finally {
    appBusy.delete(app.name);
    await refreshApps();
  }
}

async function removeApp(app) {
  const ok = await removeDialog({
    title: t('delete_named', { name: app.name }),
    text: t('delete_app_text', { name: app.name, url: app.url }),
    notes: [
      ...(app.public ? [[t('note_public_ends'), true]] : []),
      [t('note_app_data_kept', { name: app.name })],
      [t('note_code_kept', { project: app.project || '' })],
      [t('note_ts_machine', { name: app.name })],
    ],
    name: app.name,
  });
  if (ok && await appAction(app, 'remove', { confirm: app.name })) toast(t('deleted', { name: app.name }));
}

async function refresh() {
  try {
    const body = await api('/api/projects');
    projects = body.projects;
    homeStatus = body.home;
    renderProjects();
    renderTabs();
  } catch { /* the next poll tries again */ }
}

async function refreshStatus() {
  try {
    serverStatus = await api('/api/status');
    renderSetup();
  } catch { /* the next poll tries again */ }
}

function urlRow(url) {
  const row = document.createElement('li');
  const link = document.createElement('a');
  link.href = url;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  link.textContent = url;
  const copy = button(t('copy'), async () => {
    try {
      await navigator.clipboard.writeText(url);
      toast(t('copied'));
    } catch {
      toast(t('copy_failed'));
    }
  });
  row.append(link, copy);
  return row;
}

async function openTextView() {
  if (!activeName) return;
  try {
    const { text, urls } = await api(`/api/projects/${encodeURIComponent(activeName)}/text`);
    $('text-body').textContent = text;
    $('text-urls').replaceChildren(...urls.map(urlRow));
    $('textview').showModal();
    $('text-body').scrollTop = $('text-body').scrollHeight;
  } catch (err) {
    toast(err.message);
  }
}

function setupKeys() {
  const keys = [
    ['Esc', '\x1b'], ['⇧Tab', '\x1b[Z'], ['Tab', '\t'], ['↑', '\x1b[A'], ['↓', '\x1b[B'],
    ['←', '\x1b[D'], ['→', '\x1b[C'], ['Enter', '\r'], ['Ctrl+C', '\x03'],
    ['1', '1'], ['2', '2'], ['3', '3'], ['/', '/'],
  ];
  $('keys').replaceChildren(...keys.map(([label, data]) => {
    const key = button(label, () => sessions.get(activeName)?.send(data));
    key.addEventListener('pointerdown', (e) => e.preventDefault()); // keep the keyboard up
    return key;
  }));
}

function setupComposer() {
  const box = $('send-text');
  const grow = () => {
    box.style.height = 'auto';
    box.style.height = `${box.scrollHeight + 2}px`;
  };
  box.addEventListener('input', grow);
  box.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) $('send-form').requestSubmit();
  });
  $('send-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!activeName || !box.value.trim()) return;
    try {
      await post(`/api/projects/${encodeURIComponent(activeName)}/send`, { text: box.value });
      box.value = '';
      grow();
    } catch (err) {
      toast(err.message); // the text stays in the box
    }
  });
}

async function attachImages(files) {
  const session = sessions.get(activeName);
  const images = [...files].filter((file) => file.type.startsWith('image/'));
  if (!session || !images.length) return;
  toast(t('sending_images'));
  let attached = 0;
  for (const image of images) {
    try {
      if (image.size > MAX_IMAGE) throw new Error(t('image_too_big'));
      const res = await fetch(`/api/projects/${encodeURIComponent(session.name)}/upload`, {
        method: 'POST',
        headers: { 'Content-Type': image.type },
        body: image,
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(errorText(body));
      session.send(`\x1b[200~${body.path} \x1b[201~`); // into the CLI's input, not submitted
      attached += 1;
    } catch (err) {
      toast(err.message);
      return;
    }
  }
  toast(t('images_attached', { n: attached }));
  if (!isPhone()) session.term.focus();
}

function setupAttachments() {
  const input = $('attach-input');
  const choose = () => input.click();
  $('pc-attach').addEventListener('click', choose);
  $('phone-attach').addEventListener('click', choose);
  input.addEventListener('change', () => {
    attachImages(input.files);
    input.value = '';
  });

  // Capture, so an image never reaches xterm; pasted text goes on as usual.
  document.addEventListener('paste', (e) => {
    const files = [...(e.clipboardData?.files || [])];
    if (!activeName || !files.some((file) => file.type.startsWith('image/'))) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    attachImages(files);
  }, true);

  const area = $('terms');
  area.addEventListener('dragover', (e) => {
    if (!e.dataTransfer?.types.includes('Files')) return;
    e.preventDefault();
    area.classList.add('dropping');
  }, true);
  area.addEventListener('dragleave', () => area.classList.remove('dropping'), true);
  area.addEventListener('drop', (e) => {
    area.classList.remove('dropping');
    if (!e.dataTransfer?.files.length) return;
    e.preventDefault();
    e.stopPropagation();
    attachImages(e.dataTransfer.files);
  }, true);
}

const MODEL_KEY = 'devdeck.opencode-model';

async function loadModels() {
  // Refreshed each time opencode is picked: a connection added in the admin page, or a model server that was
  // just started, shows up then.
  const select = $('new-model');
  const note = $('model-note');
  const previous = select.value || localStorage.getItem(MODEL_KEY);
  select.replaceChildren(new Option(t('model_loading'), ''));
  note.hidden = true;
  let models = [];
  try {
    const body = await api('/api/opencode/models');
    models = body.models;
    if (!body.installed) note.textContent = t('agents_missing', { names: 'opencode' });
    else if (!models.length) note.textContent = t('model_none');
    note.hidden = models.length > 0;
  } catch (err) {
    toast(err.message);
  }
  select.replaceChildren();
  const groups = new Map();
  for (const id of models) {
    const provider = id.split('/')[0];
    if (!groups.has(provider)) {
      groups.set(provider, document.createElement('optgroup'));
      groups.get(provider).label = provider;
      select.append(groups.get(provider));
    }
    groups.get(provider).append(new Option(id.slice(provider.length + 1), id));
  }
  if (models.includes(previous)) select.value = previous;
}

function setupHome() {
  const form = $('create');
  const syncModelRow = () => {
    const show = form.elements.agent.value === 'opencode';
    $('model-row').hidden = !show;
    if (show) loadModels();
  };
  for (const radio of form.elements.agent) radio.addEventListener('change', syncModelRow);
  syncModelRow();
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const name = form.elements.name.value.trim();
    const agent = form.elements.agent.value;
    const model = agent === 'opencode' ? form.elements.model.value : undefined;
    if (model) localStorage.setItem(MODEL_KEY, model);
    try {
      const { warning } = await post('/api/projects', { name, agent, model, lang: currentLang() });
      if (warning) toast(t(`warn_${warning}`));
      form.elements.name.value = '';
      location.hash = projectHash(name);
    } catch (err) {
      toast(err.message);
    }
  });
  for (const nav of $('home-nav').querySelectorAll('button[data-hash]')) {
    nav.addEventListener('click', () => { location.hash = nav.dataset.hash; });
  }
  $('home-shell').addEventListener('click', () => { location.hash = projectHash(HOME_TAB); });
  $('apps-reload').addEventListener('click', refreshApps);
  const select = $('lang');
  select.value = currentLang();
  select.addEventListener('change', () => {
    setLang(select.value);
    renderProjects();
    renderTabs();
    renderSetup();
    if (apps) renderApps();
  });
}

function setupViewport() {
  // Keeps the input box above the on-screen keyboard.
  const update = () => {
    const height = window.visualViewport?.height || window.innerHeight;
    if (!height) return; // a page loaded in the background measures zero
    document.documentElement.style.setProperty('--app-height', `${height}px`);
    window.scrollTo(0, 0);
  };
  document.addEventListener('visibilitychange', update);
  window.visualViewport?.addEventListener('resize', update);
  window.addEventListener('resize', update);
  update();
}

function setup() {
  $('open-go').addEventListener('click', () => {
    openUrl($('open-url').textContent);
    $('open-link').hidden = true;
  });
  $('open-close').addEventListener('click', () => { $('open-link').hidden = true; });
  document.body.classList.toggle('phone', isPhone());
  applyI18n();
  setupViewport();
  setupKeys();
  setupComposer();
  setupHome();
  setupAttachments();

  $('home-tab').addEventListener('click', () => { location.hash = '#/'; });
  $('phone-back').addEventListener('click', () => { location.hash = '#/'; });
  $('phone-text').addEventListener('click', openTextView);
  $('pc-text').addEventListener('click', openTextView);
  $('text-close').addEventListener('click', () => $('textview').close());
  $('text-copy').addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText($('text-body').textContent);
      toast(t('copied'));
    } catch {
      toast(t('copy_failed'));
    }
  });

  window.addEventListener('hashchange', route);
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState !== 'visible') return;
    refresh();
    const session = sessions.get(activeName);
    if (session?.opened && session.ws?.readyState > WebSocket.OPEN) session.connect();
  });
  // Ctrl+W in a browser tab would close devdeck, not the terminal; an installed app has no such shortcut.
  window.addEventListener('beforeunload', (e) => {
    if (!isPhone() && sessions.size && !matchMedia('(display-mode: standalone)').matches) e.preventDefault();
  });
  setInterval(() => { if (document.visibilityState === 'visible') refresh(); }, 3000);
  setInterval(() => { if (document.visibilityState === 'visible' && !activeName) refreshStatus(); }, 10000);
  // Listing apps runs docker on the host, so it is polled less often, and only while that view is open.
  setInterval(() => {
    if (document.visibilityState === 'visible' && !activeName && homeView() === 'apps' && !appBusy.size) refreshApps();
  }, 15000);
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});
}

async function start() {
  setup();
  await Promise.all([refresh(), refreshStatus()]);
  if (!isPhone()) {
    for (const name of storedTabs()) {
      if (find(name)?.agent && !sessions.has(name) && name !== currentRoute()) sessions.set(name, new Session(name));
    }
    renderTabs();
  }
  await route();
  // Restored tabs attach when first shown, so they don't resize a session being used elsewhere.
}

start();
