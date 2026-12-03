// devdeck admin page - SPDX-License-Identifier: GPL-3.0-or-later
'use strict';

const STRINGS = {
  en: {
    open_devdeck: 'Open devdeck', language: 'Language', apps: 'Deployed apps', reload: 'Reload',
    no_apps: 'No deployed apps yet.', notifications: 'Notifications',
    notify_hint: 'Where devdeck sends "the AI finished", "waiting for you", deploys and approvals. Set ntfy, Discord, or both.',
    ntfy_url: 'ntfy topic URL (e.g. https://ntfy.sh/a-long-random-topic)', ntfy_token: 'ntfy access token (optional)',
    discord_webhook: 'Discord webhook URL', notify_lang: 'Language of server notifications',
    secret_fields_hint: 'Saved tokens and webhooks are not shown again. Leave a field empty to keep the saved value.',
    save: 'Save', send_test: 'Send a test', clear_token: 'Remove ntfy token', clear_discord: 'Remove Discord webhook',
    devices: 'Allowed devices',
    devices_hint: 'Only these tailnet devices can open devdeck and this page. devbox can read this list but not change it.',
    tailnet_devices: 'Your tailnet devices', ip: 'Tailnet IP', label: 'Name (optional)', allow: 'Allow',
    remove_device: 'Remove', allowed: 'Allowed', online: 'online', offline: 'offline',
    builds: 'Builds', builds_text: 'Builds sent with publish-build are saved on the server in {dir}/builds/<project>/. Sync that folder to your PC (e.g. with Syncthing) if you like.',
    tailnet_only: 'Tailnet only', public: 'Public', pending: 'Waiting for approval',
    approve: 'Approve public access', unpublish: 'Make tailnet-only', stop: 'Stop', start: 'Start', delete: 'Delete',
    secrets: 'Secrets', logs: 'Logs', copy: 'Copy', close: 'Close', cancel: 'Cancel', copied: 'Copied',
    project: 'Project', running: 'Running', partial: 'Partly running', stopped: 'Stopped',
    approve_confirm: 'Make {name} public on the internet? Anyone with the URL can open it.\n{url}',
    delete_title: 'Delete {name}', delete_text: '{name} is stopped and removed. Its data folder and secrets stay on the server; remove the machine from the Tailscale admin console yourself if you want.',
    type_to_confirm: 'Type {name} to confirm', saved: 'Saved', test_sent: 'Test sent: {result}',
    test_none: 'Nothing is set up yet', ok: 'OK', done: 'Done', no_secrets: 'This app has no secrets.',
    err_ntfy_url: 'The ntfy URL must look like https://host/topic', err_discord_webhook: 'That is not a Discord webhook URL',
    err_bad_ip: 'That is not an IP address', err_self_remove: 'You cannot remove the device you are using',
    err_type_name: 'The name you typed does not match', err_unknown: 'Something went wrong',
  },
  ja: {
    open_devdeck: 'devdeck を開く', language: '言語', apps: 'デプロイ済みアプリ', reload: '更新',
    no_apps: 'デプロイ済みのアプリはまだありません。', notifications: '通知',
    notify_hint: '「AI が終わった」「入力待ち」、デプロイや承認の通知の送り先です。ntfy と Discord のどちらか、または両方を設定できます。',
    ntfy_url: 'ntfy のトピック URL (例: https://ntfy.sh/長くてランダムなトピック名)', ntfy_token: 'ntfy のアクセストークン (任意)',
    discord_webhook: 'Discord の Webhook URL', notify_lang: 'サーバーからの通知の言語',
    secret_fields_hint: '保存したトークンと Webhook は再表示しません。空のままにすると保存済みの値を使い続けます。',
    save: '保存', send_test: 'テスト送信', clear_token: 'ntfy トークンを削除', clear_discord: 'Discord Webhook を削除',
    devices: '許可した端末',
    devices_hint: 'ここにある tailnet の端末だけが devdeck とこのページを開けます。devbox はこの一覧を読めますが、変更はできません。',
    tailnet_devices: 'あなたの tailnet の端末', ip: 'tailnet の IP', label: '名前 (任意)', allow: '許可',
    remove_device: '削除', allowed: '許可済み', online: 'オンライン', offline: 'オフライン',
    builds: 'ビルド成果物', builds_text: 'publish-build で渡されたファイルは、サーバーの {dir}/builds/<プロジェクト>/ に保存されます。必要なら Syncthing などで PC と同期してください。',
    tailnet_only: 'tailnet 内のみ', public: '公開中', pending: '承認待ち',
    approve: '公開を承認', unpublish: 'tailnet 内だけに戻す', stop: '停止', start: '起動', delete: '削除',
    secrets: 'シークレット', logs: 'ログ', copy: 'コピー', close: '閉じる', cancel: 'キャンセル', copied: 'コピーしました',
    project: 'プロジェクト', running: '動作中', partial: '一部だけ動作中', stopped: '停止中',
    approve_confirm: '{name} をインターネットに公開しますか？ URL を知っている人なら誰でも開けるようになります。\n{url}',
    delete_title: '{name} を削除', delete_text: '{name} を停止して削除します。データフォルダとシークレットはサーバーに残ります。Tailscale 管理画面のマシンは、必要なら自分で削除してください。',
    type_to_confirm: '確認のため {name} と入力してください', saved: '保存しました', test_sent: 'テスト送信: {result}',
    test_none: 'まだ何も設定されていません', ok: 'OK', done: '完了しました', no_secrets: 'このアプリにシークレットはありません。',
    err_ntfy_url: 'ntfy の URL は https://ホスト/トピック の形にしてください', err_discord_webhook: 'Discord の Webhook URL ではありません',
    err_bad_ip: 'IP アドレスではありません', err_self_remove: '今使っている端末は削除できません',
    err_type_name: '入力した名前が一致しません', err_unknown: 'エラーが起きました',
  },
  zh: {
    open_devdeck: '打开 devdeck', language: '语言', apps: '已部署的应用', reload: '刷新',
    no_apps: '还没有已部署的应用。', notifications: '通知',
    notify_hint: '“AI 已完成”“等待输入”、部署和批准等通知的发送目标。可以设置 ntfy、Discord 或两者。',
    ntfy_url: 'ntfy 主题 URL（例如 https://ntfy.sh/一个很长的随机主题）', ntfy_token: 'ntfy 访问令牌（可选）',
    discord_webhook: 'Discord Webhook URL', notify_lang: '服务器通知的语言',
    secret_fields_hint: '已保存的令牌和 Webhook 不会再次显示。留空则继续使用已保存的值。',
    save: '保存', send_test: '发送测试', clear_token: '删除 ntfy 令牌', clear_discord: '删除 Discord Webhook',
    devices: '已允许的设备',
    devices_hint: '只有这里的 tailnet 设备可以打开 devdeck 和此页面。devbox 可以读取此列表，但不能修改。',
    tailnet_devices: '你的 tailnet 设备', ip: 'tailnet IP', label: '名称（可选）', allow: '允许',
    remove_device: '删除', allowed: '已允许', online: '在线', offline: '离线',
    builds: '构建产物', builds_text: '通过 publish-build 发送的文件保存在服务器的 {dir}/builds/<项目>/ 中。如有需要，可用 Syncthing 等同步到电脑。',
    tailnet_only: '仅 tailnet 内', public: '已公开', pending: '等待批准',
    approve: '批准公开', unpublish: '改回仅 tailnet 内', stop: '停止', start: '启动', delete: '删除',
    secrets: '密钥', logs: '日志', copy: '复制', close: '关闭', cancel: '取消', copied: '已复制',
    project: '项目', running: '运行中', partial: '部分运行', stopped: '已停止',
    approve_confirm: '要把 {name} 公开到互联网吗？任何知道 URL 的人都能打开。\n{url}',
    delete_title: '删除 {name}', delete_text: '将停止并删除 {name}。数据文件夹和密钥会保留在服务器上。如有需要，请自行在 Tailscale 管理后台删除该设备。',
    type_to_confirm: '请输入 {name} 以确认', saved: '已保存', test_sent: '测试已发送：{result}',
    test_none: '尚未设置任何通知', ok: '成功', done: '已完成', no_secrets: '此应用没有密钥。',
    err_ntfy_url: 'ntfy URL 必须是 https://主机/主题 的形式', err_discord_webhook: '这不是 Discord Webhook URL',
    err_bad_ip: '这不是 IP 地址', err_self_remove: '不能删除正在使用的设备',
    err_type_name: '输入的名称不一致', err_unknown: '出错了',
  },
};

const $ = (id) => document.getElementById(id);
const LANG_KEY = 'devdeck.lang';
let lang = (() => {
  try { if (STRINGS[localStorage.getItem(LANG_KEY)]) return localStorage.getItem(LANG_KEY); } catch { /* */ }
  for (const tag of navigator.languages || []) if (STRINGS[tag.toLowerCase().split('-')[0]]) return tag.toLowerCase().split('-')[0];
  return 'en';
})();
let state = null;
const busy = new Set();

function t(key, vars = {}) {
  const text = STRINGS[lang][key] ?? STRINGS.en[key] ?? key;
  return text.replace(/\{(\w+)\}/g, (_, k) => String(vars[k] ?? ''));
}

function applyI18n() {
  document.documentElement.lang = { en: 'en', ja: 'ja', zh: 'zh-CN' }[lang];
  for (const el of document.querySelectorAll('[data-i18n]')) el.textContent = t(el.dataset.i18n);
  for (const el of document.querySelectorAll('[data-i18n-label]')) el.setAttribute('aria-label', t(el.dataset.i18nLabel));
  for (const el of document.querySelectorAll('[data-i18n-placeholder]')) el.placeholder = t(el.dataset.i18nPlaceholder);
}

let toastTimer;
function toast(text) {
  $('toast').textContent = text;
  $('toast').hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $('toast').hidden = true; }, 5000);
}

async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const key = `err_${data.error}`;
    throw new Error(STRINGS.en[key] ? t(key) : data.error ? `${t('err_unknown')}: ${data.error}` : t('err_unknown'));
  }
  return data;
}

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  Object.assign(node, props);
  node.append(...children.filter((c) => c !== null && c !== undefined));
  return node;
}

function btn(label, onClick, className = '') {
  const b = el('button', { type: 'button', textContent: label, className });
  b.addEventListener('click', onClick);
  return b;
}

function appStatus(services) {
  const states = Object.values(services || {});
  if (states.length && states.every((s) => s === 'running')) return 'running';
  return states.includes('running') ? 'partial' : 'stopped';
}

function renderApps() {
  const apps = state?.apps || [];
  $('apps-empty').hidden = apps.length > 0;
  $('apps').replaceChildren(...apps.map((app) => {
    const status = appStatus(app.services);
    const exposure = app.public
      ? el('span', { className: 'badge public', textContent: t('public') })
      : app.funnel_pending
        ? el('span', { className: 'badge pending', textContent: t('pending') })
        : el('span', { className: 'badge', textContent: t('tailnet_only') });
    const title = el('div', { className: 'title' },
      el('span', { className: `dot ${status}` }),
      el('a', { href: app.url, target: '_blank', rel: 'noopener noreferrer', textContent: app.name }),
      exposure);
    const meta = el('div', { className: 'meta', textContent: `${t('project')}: ${app.project} · ${t(status)} · ${app.url}` });
    const isBusy = busy.has(app.name);
    const actions = el('div', { className: 'actions' });
    if (app.funnel_pending) actions.append(btn(t('approve'), () => approve(app), 'primary'));
    if (app.public) actions.append(btn(t('unpublish'), () => act(app, 'unpublish')));
    actions.append(
      btn(status === 'stopped' ? t('start') : t('stop'), () => act(app, status === 'stopped' ? 'start' : 'stop')),
      btn(t('logs'), () => showLogs(app)),
    );
    if (app.secrets.length) actions.append(btn(t('secrets'), () => showSecrets(app)));
    actions.append(btn(t('delete'), () => removeApp(app), 'remove'));
    for (const b of actions.querySelectorAll('button')) b.disabled = isBusy;
    return el('li', {}, el('div', { className: 'info' }, title, meta), actions);
  }));
}

function renderNotify() {
  const n = state.notify;
  $('ntfy-url').value = n.ntfy_url;
  $('ntfy-token').value = '';
  $('ntfy-token').placeholder = n.ntfy_token || '';
  $('discord').value = '';
  $('discord').placeholder = n.discord_webhook || 'https://discord.com/api/webhooks/…';
  $('notify-lang').value = n.lang;
  $('clear-token').hidden = !n.ntfy_token;
  $('clear-discord').hidden = !n.discord_webhook;
}

function renderDevices() {
  const allowed = new Set(state.devices.map((d) => d.ip));
  $('devices').replaceChildren(...state.devices.map((d) => el('li', {},
    el('div', { className: 'info' },
      el('div', { className: 'title', textContent: d.label || d.ip }),
      el('div', { className: 'meta', textContent: d.ip })),
    el('div', { className: 'actions' }, btn(t('remove_device'), () => setDevice(d.ip, '', false), 'remove')))));
  $('tailnet-devices').replaceChildren(...state.tailnet_devices.map((d) => el('li', {},
    el('div', { className: 'info' },
      el('div', { className: 'title' }, el('span', { className: `dot ${d.online ? 'running' : ''}` }), d.name || d.ip),
      el('div', { className: 'meta', textContent: [d.ip, d.os, d.user, t(d.online ? 'online' : 'offline')].filter(Boolean).join(' · ') })),
    el('div', { className: 'actions' }, allowed.has(d.ip)
      ? el('span', { className: 'badge', textContent: t('allowed') })
      : btn(t('allow'), () => setDevice(d.ip, d.name, true))))));
  $('builds-text').textContent = t('builds_text', { dir: state.data_dir });
}

function render() {
  if (!state) return;
  $('devdeck-link').href = state.devdeck_url;
  renderApps();
  renderNotify();
  renderDevices();
}

async function refresh() {
  try {
    state = await api('/api/state');
    render();
  } catch (err) {
    toast(err.message);
  }
}

async function act(app, action, body = {}) {
  busy.add(app.name);
  renderApps();
  try {
    await api(`/api/apps/${encodeURIComponent(app.name)}/${action}`, body);
    toast(t('done'));
  } catch (err) {
    toast(err.message);
  } finally {
    busy.delete(app.name);
    await refresh();
  }
}

function approve(app) {
  if (confirm(t('approve_confirm', { name: app.name, url: app.url }))) act(app, 'approve');
}

function removeApp(app) {
  const dialog = $('remove');
  const input = $('remove-name');
  $('remove-title').textContent = t('delete_title', { name: app.name });
  $('remove-text').textContent = t('delete_text', { name: app.name });
  $('remove-label').textContent = t('type_to_confirm', { name: app.name });
  input.value = '';
  $('remove-ok').disabled = true;
  input.oninput = () => { $('remove-ok').disabled = input.value !== app.name; };
  dialog.returnValue = '';
  dialog.addEventListener('close', () => {
    if (dialog.returnValue === 'yes' && input.value === app.name) act(app, 'remove', { confirm: app.name });
  }, { once: true });
  dialog.showModal();
  input.focus();
}

function view(title, text) {
  $('viewer-title').textContent = title;
  $('viewer-body').textContent = text;
  $('viewer').showModal();
}

async function showSecrets(app) {
  try {
    const { secrets } = await api(`/api/apps/${encodeURIComponent(app.name)}/secrets`);
    const lines = Object.entries(secrets).map(([k, v]) => `${k}=${v}`);
    view(`${app.name}: ${t('secrets')}`, lines.join('\n') || t('no_secrets'));
  } catch (err) {
    toast(err.message);
  }
}

async function showLogs(app) {
  try {
    const { logs } = await api(`/api/apps/${encodeURIComponent(app.name)}/logs`);
    view(`${app.name}: ${t('logs')}`, logs);
    $('viewer-body').scrollTop = $('viewer-body').scrollHeight;
  } catch (err) {
    toast(err.message);
  }
}

async function setDevice(ip, label, allow) {
  try {
    const { devices } = await api('/api/devices', { ip, label, allow });
    state.devices = devices;
    renderDevices();
  } catch (err) {
    toast(err.message);
  }
}

async function saveNotify(extra = {}) {
  const body = { ntfy_url: $('ntfy-url').value.trim(), lang: $('notify-lang').value, ...extra };
  if ($('ntfy-token').value) body.ntfy_token = $('ntfy-token').value;
  if ($('discord').value) body.discord_webhook = $('discord').value;
  try {
    state.notify = await api('/api/notify', body);
    renderNotify();
    toast(t('saved'));
    return true;
  } catch (err) {
    toast(err.message);
    return false;
  }
}

function setup() {
  applyI18n();
  $('lang').value = lang;
  $('lang').addEventListener('change', () => {
    lang = $('lang').value;
    try { localStorage.setItem(LANG_KEY, lang); } catch { /* */ }
    applyI18n();
    render();
  });
  $('reload').addEventListener('click', refresh);
  $('notify-form').addEventListener('submit', (e) => { e.preventDefault(); saveNotify(); });
  $('clear-token').addEventListener('click', () => saveNotify({ ntfy_token: '' }));
  $('clear-discord').addEventListener('click', () => saveNotify({ discord_webhook: '' }));
  $('notify-test').addEventListener('click', async () => {
    try {
      const { results } = await api('/api/notify/test', {});
      const parts = Object.entries(results).map(([k, v]) => `${k}: ${v || t('ok')}`);
      toast(parts.length ? t('test_sent', { result: parts.join(', ') }) : t('test_none'));
    } catch (err) {
      toast(err.message);
    }
  });
  $('device-form').addEventListener('submit', (e) => {
    e.preventDefault();
    setDevice($('device-ip').value.trim(), $('device-label').value.trim(), true);
    $('device-ip').value = '';
    $('device-label').value = '';
  });
  $('viewer-close').addEventListener('click', () => $('viewer').close());
  $('viewer-copy').addEventListener('click', async () => {
    try { await navigator.clipboard.writeText($('viewer-body').textContent); toast(t('copied')); } catch { /* */ }
  });
  refresh();
  setInterval(() => { if (document.visibilityState === 'visible' && !busy.size && !document.querySelector('dialog[open]')) refresh(); }, 20000);
}

setup();
