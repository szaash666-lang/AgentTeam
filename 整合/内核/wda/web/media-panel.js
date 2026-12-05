// The same panel runs in the native workbench and the DS Bot sidebar iframe.
const DAY = 24 * 60 * 60 * 1000;
const labels = {
  submitting: '正在提交', unknown: '待确认提交结果', queued: '排队中', running: '生成中',
  succeeded: '已生成', failed: '生成失败', cancelled: '已取消', expired: '已过期',
};
const pending = status => status === 'queued' || status === 'running';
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
    const validUrl = job.hasResult && Date.now() < job.finishedAt + DAY;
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
      job.taskId = data.task_id || job.taskId;
      job.status = data.status || (job.kind === 'image' ? 'succeeded' : 'queued');
      job.detail = data.detail || '';
      if (job.status === 'succeeded') {
        // Store the local request/task reference. The API redirects to the
        // short-lived provider URL only after checking the browser's ownership.
        job.hasResult = Boolean(resultUrl(data.url));
        job.finishedAt = Date.now();
      } else if (job.kind === 'video' && !job.taskId && pending(job.status)) {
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
  const timer = setInterval(poll, 5000);
  return () => {
    alive = false;
    clearInterval(timer);
    changes.removeEventListener('job', onJob);
    window.removeEventListener('storage', onStorage);
  };
}
