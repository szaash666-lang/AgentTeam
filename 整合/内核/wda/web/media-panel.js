// The same panel runs in the native workbench and the DS Bot sidebar iframe.
const DAY = 24 * 60 * 60 * 1000;
const labels = {
  submitting: '正在提交', unknown: '待确认提交结果', queued: '排队中', running: '生成中',
  succeeded: '已生成', failed: '生成失败', cancelled: '已取消', expired: '已过期',
};
const pending = status => status === 'queued' || status === 'running';
const resultDeadline = job => job.expiresAt ?? (job.finishedAt + DAY);
const inFlight = new Set();
const changes = new EventTarget();

function uuid() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const hex = Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('');
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join('-');
}

function resultUrl(value) {
  try {
    const url = new URL(value);
    return url.protocol === 'https:' ? url.href : '';
  } catch { return ''; }
}

function element(tag, text) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  return node;
}

const providers = new Map([
  ['youtube', 'YouTube'],
  ['instagram', 'Instagram Reels'],
  ['instagram-standalone', 'Instagram Reels'],
]);
const visibilityLabels = new Map([['private', '私享'], ['unlisted', '持链接可看'], ['public', '公开']]);
const deliveryLabels = new Map([
  ['submitted', 'Postiz 已接单，等待发布'],
  ['published', '已发布'],
  ['failed', '发布失败'],
  ['unknown', '提交结果待确认'],
]);

function platformLink(provider, value) {
  try {
    const url = new URL(value);
    if (url.protocol !== 'https:' || url.username || url.password || url.port) return '';
    if (provider === 'youtube') {
      let id;
      if (url.hostname === 'youtu.be') id = url.pathname.slice(1);
      else if (['www.youtube.com', 'youtube.com', 'm.youtube.com'].includes(url.hostname)) {
        id = url.pathname === '/watch' ? url.searchParams.get('v') : url.pathname.match(/^\/shorts\/([\w-]+)\/?$/)?.[1];
      }
      return id && /^[\w-]{11}$/.test(id) ? 'https://www.youtube.com/watch?v=' + id : '';
    }
    if (['instagram', 'instagram-standalone'].includes(provider) && ['instagram.com', 'www.instagram.com'].includes(url.hostname)) {
      const path = url.pathname.match(/^\/(reel|p)\/([\w-]+)\/?$/);
      if (path) return 'https://www.instagram.com/' + path[1] + '/' + path[2] + '/';
    }
  } catch { /* Only link to a recognized platform post. */ }
  return '';
}

// Reuse the editor while this document is open. Only a new user action may
// contact Postiz, including after navigating away during a publish request.
const distributionEditors = new Map();
function videoDistribution(job, uid, call) {
  const key = 'agentteam-distribution:' + JSON.stringify([uid, job.taskId]);
  let editor = distributionEditors.get(key);
  if (!editor) {
    editor = createDistributionEditor(key, job.taskId, call);
    distributionEditors.set(key, editor);
  }
  editor.setDeadline(job.status === 'succeeded' && job.hasResult ? resultDeadline(job) : 0);
  return editor.node;
}

function createDistributionEditor(key, taskId, call) {
  let draft;
  try { draft = JSON.parse(sessionStorage.getItem(key)); } catch { /* Session storage is optional. */ }
  const selected = new Set(Array.isArray(draft?.selected) ? draft.selected : []);
  let channels = (Array.isArray(draft?.channels) ? draft.channels : []).filter(c => c?.id && providers.has(c.provider));
  let deliveries = new Map((Array.isArray(draft?.deliveries) ? draft.deliveries : []).filter(d => d?.channel_id).map(d => [d.channel_id, d]));
  function locked(id) {
    const delivery = deliveries.get(id);
    return delivery && !(delivery.status === 'failed' && delivery.retryable === true && delivery.retry_token);
  }
  for (const id of selected) if (locked(id) || !channels.some(c => c.id === id)) selected.delete(id);
  let deadline = 0;
  let busy = false;
  const node = element('details');
  node.className = 'media-distribution';
  node.innerHTML = `
    <summary>分发视频</summary>
    <div class="media-distribution-body">
      <div class="media-actions">
        <button type="button" class="btn s" data-discover>读取发布账号</button>
        <button type="button" class="btn s" data-refresh>刷新发布状态</button>
      </div>
      <p role="status" data-notice></p>
      <fieldset data-fields hidden>
        <legend>选择发布账号（最多 10 个）</legend>
        <div class="media-accounts" data-accounts></div>
        <label data-title-row hidden>YouTube 标题（1–100 字）<input type="text" minlength="1" maxlength="100" data-title></label>
        <label>说明（可选，最多 2200 字）<textarea rows="2" maxlength="2200" data-caption></textarea></label>
        <label data-visibility-row hidden>YouTube 可见性
          <select data-visibility>
            <option value="private">私享（仅自己及指定用户可看）</option>
            <option value="unlisted">不公开列出（持链接可看）</option>
            <option value="public">公开（任何人可看）</option>
          </select>
        </label>
        <label class="media-choice" data-kids-row hidden><input type="checkbox" data-kids>此视频面向儿童</label>
        <p data-instagram hidden>Instagram Reels 沿用账号可见性，公开账号的作品将公开发布。</p>
        <label class="media-choice"><input type="checkbox" data-consent>我同意将此视频和填写的发布信息发送到 Postiz，立即发布至所选账号。</label>
        <button type="button" class="btn p" data-publish>确认发布</button>
      </fieldset>
      <ul class="media-deliveries" aria-label="各账号发布状态" aria-live="polite"></ul>
    </div>`;
  const get = selector => node.querySelector(selector);
  const discover = get('[data-discover]'), refresh = get('[data-refresh]'), publish = get('[data-publish]');
  const fields = get('fieldset'), accounts = get('[data-accounts]'), receipts = get('ul');
  const title = get('[data-title]'), caption = get('[data-caption]'), consent = get('[data-consent]'), notice = get('[data-notice]');
  const visibility = get('[data-visibility]');
  const madeForKids = get('[data-kids]');
  visibility.value = visibilityLabels.has(draft?.visibility) ? draft.visibility : 'private';
  madeForKids.checked = draft?.madeForKids === true;
  node.open = draft?.open === true;
  title.value = typeof draft?.title === 'string' ? draft.title : '';
  caption.value = typeof draft?.caption === 'string' ? draft.caption : '';

  function save() {
    try {
      sessionStorage.setItem(key, JSON.stringify({open: node.open, title: title.value, caption: caption.value,
        visibility: visibility.value, madeForKids: madeForKids.checked, selected: [...selected], channels,
        deliveries: [...deliveries.values()].map(({retry_token, ...receipt}) => receipt)}));
    } catch { /* The live editor still holds the draft. */ }
  }

  function update() {
    const expired = Date.now() >= deadline;
    discover.hidden = expired;
    discover.disabled = refresh.disabled = fields.disabled = busy;
    fields.hidden = expired || !channels.length;
    const selectedChannels = channels.filter(c => selected.has(c.id));
    const hasYouTube = selectedChannels.some(c => c.provider === 'youtube');
    get('[data-title-row]').hidden = get('[data-visibility-row]').hidden = get('[data-kids-row]').hidden = !hasYouTube;
    get('[data-instagram]').hidden = !selectedChannels.some(c => c.provider.startsWith('instagram'));
    const size = [...title.value.trim()].length;
    publish.disabled = busy || expired || !consent.checked || (hasYouTube && (size < 1 || size > 100)) || [...caption.value].length > 2200
      || selected.size < 1 || selected.size > 10;
    publish.textContent = selected.size ? '确认发布至 ' + selected.size + ' 个账号' : '确认发布';
    for (const input of accounts.querySelectorAll('input')) {
      input.disabled = locked(input.value) || (!input.checked && selected.size >= 10);
    }
  }
  function drawAccounts() {
    accounts.replaceChildren();
    for (const channel of channels) {
      const label = element('label');
      label.className = 'media-choice';
      const box = element('input');
      box.type = 'checkbox';
      box.value = channel.id;
      box.checked = selected.has(channel.id);
      box.onchange = () => {
        if (box.checked) selected.add(channel.id); else selected.delete(channel.id);
        consent.checked = false;
        save();
        update();
      };
      label.append(box, document.createTextNode(channel.name + ' · ' + providers.get(channel.provider)));
      accounts.append(label);
    }
  }
  function drawReceipts() {
    receipts.replaceChildren();
    for (const d of deliveries.values()) {
      const row = element('li');
      const label = [d.name || d.channel_id, providers.get(d.provider), deliveryLabels.get(d.status) || '状态待确认'].filter(Boolean);
      if (d.provider === 'youtube' && visibilityLabels.has(d.youtube_visibility)) label.push(visibilityLabels.get(d.youtube_visibility));
      row.append(element('strong', label.join(' · ')));
      if (d.message) row.append(element('span', d.message));
      if (d.status === 'failed' && d.retryable === true) {
        const when = d.retryAt > Date.now() ? new Date(d.retryAt).toLocaleTimeString() + ' 后可重试。' : '修正后可重新勾选提交。';
        row.append(element('span', d.retry_token ? when : '刷新发布状态后可重新勾选提交。'));
      }
      const href = d.status === 'published' && platformLink(d.provider, d.url);
      if (href) {
        const link = element('a', '打开作品');
        link.href = href;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        row.append(link);
      }
      receipts.append(row);
    }
  }
  async function act(action) {
    if (busy || (action === 'publish' && publish.disabled)) return;
    const ids = [...selected];
    if (action === 'publish' && Date.now() >= deadline) {
      notice.textContent = '视频结果已过期，请重新生成后发布。';
      update();
      return;
    }
    const hasYouTube = channels.some(c => selected.has(c.id) && c.provider === 'youtube');
    const retryTokens = Object.fromEntries(ids.filter(id => deliveries.get(id)?.retry_token)
      .map(id => [id, deliveries.get(id).retry_token]));
    const submission = action === 'publish' ? {task_id: taskId, channel_ids: ids, retry_tokens: retryTokens,
      title: hasYouTube ? title.value.trim() : '', caption: caption.value.trim(), confirm: true,
      youtube_visibility: hasYouTube ? visibility.value : 'private', youtube_made_for_kids: hasYouTube && madeForKids.checked} : null;
    busy = true;
    notice.textContent = action === 'publish' ? '正在提交至 Postiz…' : '正在读取…';
    if (action === 'publish') {
      for (const id of ids) {
        const c = channels.find(c => c.id === id);
        deliveries.set(id, {channel_id: id, name: c.name, provider: c.provider, status: 'unknown',
          youtube_visibility: c.provider === 'youtube' ? submission.youtube_visibility : undefined});
      }
      selected.clear();
      visibility.value = 'private';
      madeForKids.checked = false;
      consent.checked = false;
      drawAccounts();
      drawReceipts();
      save();
    }
    update();
    try {
      if (action === 'channels') {
        const data = await call('/channels');
        channels = (data.channels || []).filter(c => c.id && providers.has(c.provider))
          .map(c => ({id: c.id, name: c.name || c.id, provider: c.provider}));
        for (const id of selected) if (!channels.some(c => c.id === id)) selected.delete(id);
        consent.checked = false;
        notice.textContent = data.detail || (channels.length ? '' : '请先在 Postiz 中连接 YouTube 或 Instagram 账号。');
      } else {
        const data = action === 'publish'
          ? await call('/publish', {method: 'POST', body: submission})
          : await call('/status?' + new URLSearchParams({task_id: taskId}));
        if (action === 'status') {
          deliveries = new Map();
          consent.checked = false;
        }
        for (const d of data.deliveries || []) {
          const url = d.status === 'published' ? platformLink(d.provider, d.url) : '';
          deliveries.set(d.channel_id, {channel_id: d.channel_id, name: d.name, provider: d.provider,
            status: d.status, message: d.message || '', url, youtube_visibility: d.youtube_visibility,
            retryable: d.retryable === true, retry_token: d.retryable === true ? d.retry_token : undefined,
            retryAt: d.retry_after > 0 ? Date.now() + d.retry_after * 1000 : 0});
          if (locked(d.channel_id)) selected.delete(d.channel_id);
        }
        notice.textContent = deliveries.size ? '' : '此视频尚无发布记录。';
      }
    } catch (error) {
      notice.textContent = (error.data?.detail || error.message || '读取失败。')
        + (action === 'publish' ? ' 请刷新发布状态核对提交结果。' : '');
    } finally {
      busy = false;
      drawAccounts();
      drawReceipts();
      save();
      update();
    }
  }
  node.ontoggle = save;
  title.oninput = caption.oninput = () => { consent.checked = false; save(); update(); };
  visibility.onchange = madeForKids.onchange = () => { consent.checked = false; save(); update(); };
  consent.onchange = update;
  discover.onclick = () => act('channels');
  refresh.onclick = () => act('status');
  publish.onclick = () => act('publish');
  drawAccounts();
  drawReceipts();
  return {node, setDeadline(value) { deadline = value; update(); }};
}

export function mountMediaPanel(host, api, uid) {
  const prefix = 'agentteam-media:' + encodeURIComponent(uid) + ':';
  const jobs = new Map();
  const cards = new Map();
  let config = null;
  let alive = true;
  let creating = false;
  host.innerHTML = `
    <form class="card media-form">
      <label for="media-kind">生成类型</label>
      <select id="media-kind"><option value="image">图片</option><option value="video">视频</option></select>
      <label for="media-prompt">提示词</label>
      <textarea id="media-prompt" rows="4" maxlength="8000" placeholder="描述你想生成的画面" required></textarea>
      <div class="media-actions"><button class="btn p" type="submit" disabled>生成图片</button>
        <span class="media-config" role="status">正在读取火山方舟配置…</span>
        <button class="btn s" type="button" data-check>检查配置</button></div>
    </form>
    <p class="media-warning" role="alert" hidden></p>
    <section aria-label="生成记录" class="media-results"></section>`;
  const form = host.querySelector('form');
  const kind = host.querySelector('select');
  const prompt = host.querySelector('textarea');
  const submit = form.querySelector('[type=submit]');
  const check = form.querySelector('[data-check]');
  const configNote = host.querySelector('.media-config');
  const warning = host.querySelector('.media-warning');
  const results = host.querySelector('.media-results');
  const uri = path => path + (path.includes('?') ? '&' : '?') + new URLSearchParams({uid});

  function storageWarning() {
    warning.hidden = false;
    warning.textContent = '浏览器无法保存生成记录。请保留本页面，并在生成后及时保存结果。';
  }
  function remember(job) {
    jobs.set(job.id, job);
    try { localStorage.setItem(prefix + job.id, JSON.stringify(job)); }
    catch { storageWarning(); }
    changes.dispatchEvent(new CustomEvent('job', {detail: {uid, job}}));
  }
  function restore() {
    try {
      for (const key of Object.keys(localStorage)) {
        if (!key.startsWith(prefix)) continue;
        let job;
        try { job = JSON.parse(localStorage.getItem(key)); } catch { continue; }
        if (job && prefix + job.id === key && ['image', 'video'].includes(job.kind)) jobs.set(job.id, job);
      }
    } catch { storageWarning(); }
  }

  function unfinishedSubmission() {
    return Array.from(jobs.values()).find(job => job.kind === kind.value && job.prompt === prompt.value.trim()
      && !job.taskId && (job.status === 'unknown' || job.status === 'submitting'));
  }

  function updateForm() {
    const ready = config?.[kind.value + '_ready'] === true;
    const what = kind.value === 'image' ? '图片' : '视频';
    const retry = unfinishedSubmission();
    const busy = creating || (retry && inFlight.has(prefix + retry.id));
    submit.textContent = busy ? '正在提交…' : retry ? '继续本次请求' : '生成' + what;
    submit.disabled = busy || !ready || !prompt.value.trim();
    if (!config) return;
    const model = config[kind.value + '_endpoint'];
    configNote.textContent = ready ? '火山方舟 · ' + (model || what) + ' · 按用量计费'
      : '请在 配置/配置.yaml 的 volcengine 段填写 ' + kind.value
        + '_endpoint，并在服务端设置 ' + (config.api_key_env || 'VOLCENGINE_ARK_API_KEY') + ' 环境变量。';
  }
  async function checkConfig() {
    check.disabled = true;
    try { config = await api(uri('/api/media/status')); }
    catch (error) {
      config = null;
      configNote.textContent = '读取配置失败：' + error.message;
    } finally { check.disabled = false; updateForm(); }
  }

  function draw(job) {
    if (!alive) return;
    const duplicate = cards.get(job.id);
    const resultRef = job.kind === 'video' ? {task_id: job.taskId} : {request_id: job.id};
    const url = uri('/api/media/result?' + new URLSearchParams(resultRef));
    const validUrl = job.hasResult && Date.now() < resultDeadline(job);
    const active = inFlight.has(prefix + job.id);
    const status = job.status === 'submitting' && !active ? 'unknown' : job.status;
    const signature = JSON.stringify([job, active, Boolean(validUrl)]);
    if (duplicate?.signature === signature) return;
    const card = element('article');
    card.className = 'card media-job';
    const tag = element('strong', (job.kind === 'image' ? '图片' : '视频') + ' · ' + (labels[status] || status));
    const date = element('time', new Date(job.created).toLocaleString());
    const head = element('header');
    head.append(tag, date);
    card.append(head, element('p', job.prompt));
    if (job.taskId) card.append(element('small', '任务号 ' + job.taskId));
    if (job.detail) card.append(element('p', job.detail));
    if (status === 'succeeded' && validUrl) {
      const preview = element(job.kind === 'image' ? 'img' : 'video');
      if (job.kind === 'image') {
        preview.alt = job.prompt;
        preview.loading = 'lazy';
        preview.referrerPolicy = 'no-referrer';
      } else {
        preview.controls = true;
        preview.preload = 'none';
        preview.playsInline = true;
      }
      preview.src = url;
      const link = element('a', job.kind === 'image' ? '打开原图' : '打开视频');
      link.href = url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      card.append(preview, link, element('small', '生成链接有效期为 24 小时，请及时保存。'));
    } else if (status === 'succeeded') {
      card.append(element('p', job.hasResult ? '结果链接已过期。' : '未收到可打开的 HTTPS 结果链接。'));
    }
    if (job.kind === 'video' && job.taskId && (status === 'succeeded' || status === 'expired')) {
      const call = (path, options) => api(uri('/api/media/distribution' + path), options);
      card.append(videoDistribution(job, uid, call));
    }
    if (!active && (status === 'unknown' || (job.taskId && pending(status)))) {
      const button = element('button', job.taskId ? '刷新状态' : '重试本次请求');
      button.type = 'button';
      button.className = 'btn s';
      button.onclick = () => run(job, Boolean(job.taskId));
      card.append(button);
    }
    if (duplicate) duplicate.card.replaceWith(card);
    else results.prepend(card);
    cards.set(job.id, {signature, card});
  }

  function applyResult(job, data) {
    job.taskId = data.task_id || job.taskId;
    job.status = data.status || (job.kind === 'image' ? 'succeeded' : 'queued');
    job.detail = data.detail || '';
    if (job.status === 'succeeded') {
      // Persist the local reference, never the provider's signed URL.
      job.hasResult = Boolean(resultUrl(data.url));
      job.finishedAt = Date.now();
      if (Number.isFinite(data.expires_at)) job.expiresAt = data.expires_at * 1000;
    }
  }

  async function openLinkedVideo(taskId) {
    let data;
    try {
      data = await api(uri('/api/media/video/task?' + new URLSearchParams({id: taskId})));
    } catch (error) {
      if (error.data?.status === 'expired' && error.data?.task_id === taskId) {
        data = error.data;
      } else {
        if (alive) {
          warning.hidden = false;
          warning.textContent = error.message || '当前浏览器无法打开这个视频任务。';
        }
        return;
      }
    }
    if (!alive || data.task_id !== taskId) return;
    const job = Array.from(jobs.values()).find(item => item.kind === 'video' && item.taskId === taskId)
      || {id: 'chat-' + taskId, kind: 'video', prompt: '主管聊天中的视频', created: Date.now()};
    applyResult(job, data);
    remember(job);
    const card = cards.get(job.id)?.card;
    const details = card?.querySelector('.media-distribution');
    if (details) details.open = true;
    card?.scrollIntoView({block: 'center'});
  }

  async function run(job, queryOnly) {
    const key = prefix + job.id;
    if (inFlight.has(key)) return;
    inFlight.add(key);
    job.detail = '';
    if (!queryOnly) job.status = 'submitting';
    remember(job);
    try {
      const data = queryOnly
        ? await api(uri('/api/media/video/task?id=' + encodeURIComponent(job.taskId)))
        : await api(uri('/api/media/' + job.kind), {
          method: 'POST', body: {prompt: job.prompt, request_id: job.id},
        });
      applyResult(job, data);
      if (job.kind === 'video' && !job.taskId && pending(job.status)) {
        job.status = 'unknown';
        job.detail = '服务尚未返回任务号。使用原请求号重试可查询提交结果。';
      }
    } catch (error) {
      if (['expired', 'failed', 'cancelled'].includes(error.data?.status)) {
        job.status = error.data.status;
      } else if (queryOnly && error.status === 404) {
        job.status = 'failed';
      } else if (!queryOnly) {
        job.status = error.status >= 400 && error.status < 500 && error.status !== 409 && error.status !== 408
          ? 'failed' : 'unknown';
      }
      job.detail = error.data?.detail || error.message;
    } finally {
      inFlight.delete(key);
      remember(job);
    }
  }

  form.onsubmit = async event => {
    event.preventDefault();
    if (submit.disabled || creating) return;
    creating = true;
    updateForm();
    const job = unfinishedSubmission() || {id: uuid(), kind: kind.value, prompt: prompt.value.trim(), created: Date.now()};
    try { await run(job, false); }
    finally { creating = false; updateForm(); }
  };
  const onJob = event => {
    if (event.detail.uid !== uid) return;
    const job = event.detail.job;
    jobs.set(job.id, job);
    draw(job);
    updateForm();
  };
  const onStorage = event => {
    if (!event.key?.startsWith(prefix) || !event.newValue) return;
    try {
      const job = JSON.parse(event.newValue);
      if (prefix + job.id === event.key) { jobs.set(job.id, job); draw(job); updateForm(); }
    } catch { /* Ignore incomplete or old browser data. */ }
  };
  let polling = false;
  async function poll() {
    if (polling || document.hidden || !alive) return;
    polling = true;
    try {
      for (const job of jobs.values()) {
        if (!alive) break;
        if (job.taskId && pending(job.status)) await run(job, true);
      }
    } finally { polling = false; }
  }

  kind.onchange = prompt.oninput = updateForm;
  check.onclick = checkConfig;
  changes.addEventListener('job', onJob);
  window.addEventListener('storage', onStorage);
  restore();
  Array.from(jobs.values()).sort((a, b) => a.created - b.created).forEach(draw);
  void checkConfig();
  void poll();
  const linkedTask = new URLSearchParams(location.search).get('video_task');
  if (linkedTask) void openLinkedVideo(linkedTask);
  const timer = setInterval(poll, 5000);
  return () => {
    alive = false;
    clearInterval(timer);
    changes.removeEventListener('job', onJob);
    window.removeEventListener('storage', onStorage);
  };
}
