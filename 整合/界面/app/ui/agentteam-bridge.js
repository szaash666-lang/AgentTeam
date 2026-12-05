// Browser entry for the DS Bot kernel shell. The native console uses the same
// browser identity and session selection, so its full workbench opens this chat.
export function bootShell(root) {
  const find = selector => root.querySelector(selector)
  const form = find('.composer')
  const input = find('textarea')
  const send = form.querySelector('[type=submit]')
  const stop = find('#abort-turn')
  const createSession = find('#create-session')
  const createGroup = find('#create-group')
  const log = find('.log')
  const error = find('[role=alert]')
  const status = find('[role=status]')
  const uid = localStorage.getItem('wda_uid') || 'local-' + Math.random().toString(36).slice(2, 12)
  localStorage.setItem('wda_uid', uid)

  let socket
  let active = null
  let loaded = false
  let turn = null
  let groupSending = false
  let retry = 0
  let listRequest = 0
  let groupRead = 0
  let groupVersion = ''
  const drafts = new Map()

  async function api(path, params = {}, body) {
    const query = new URLSearchParams({ uid, ...params })
    const response = await fetch(path + '?' + query, body === undefined ? { cache: 'no-store' } : {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    })
    if (response.status === 401) {
      location.reload()
      throw new Error('请重新登录')
    }
    const data = await response.json()
    if (!response.ok || data.ok === false) throw new Error(data.detail || data.note || response.statusText)
    return data
  }

  function report(message) {
    error.textContent = message
    error.hidden = !message
  }

  function controls() {
    const online = socket?.readyState === WebSocket.OPEN
    const isRoom = active?.room
    const busy = isRoom ? groupSending : Boolean(turn)
    stop.hidden = !turn || isRoom || turn.session !== active?.id
    send.disabled = !loaded || !input.value.trim() || busy || (!isRoom && !online)
    status.textContent = isRoom ? '群聊 · @主管 可发起任务' :
      !online ? '正在连接…' : !stop.hidden ? turn.note : '已连接'
  }

  function newTurn(session) {
    const id = 'turn-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 10)
    return { id, session, note: '正在处理…' }
  }

  function question(ask, sessionId) {
    const card = document.createElement('form')
    card.className = 'msg'
    const label = document.createElement('label')
    label.textContent = ask.question
    const options = document.createElement('select')
    for (const item of ask.options) options.add(new Option(item.text, item.text))
    label.append(options)
    const extra = document.createElement('input')
    extra.placeholder = '补充说明（可选）'
    extra.setAttribute('aria-label', '补充说明')
    const submit = document.createElement('button')
    submit.textContent = '提交回答'
    card.append(label, extra, submit)
    log.append(card)
    card.onsubmit = async event => {
      event.preventDefault()
      if (turn || socket?.readyState !== WebSocket.OPEN) return report('请在服务连接、上一轮结束后回答。')
      const answer = newTurn(sessionId)
      turn = answer
      controls()
      submit.disabled = true
      try {
        await api('/api/ask/answer', {}, { session_id: sessionId, ask_id: ask.id,
          employee_id: ask.employee_id, turn_id: answer.id, picked: options.value, extra: extra.value })
        card.remove()
      } catch (err) {
        if (turn === answer) turn = null
        report(err.message)
        submit.disabled = false
        controls()
      }
    }
  }

  function bubble(role, text, author, files = [], attachments = []) {
    const entry = document.createElement('article')
    const title = document.createElement('b')
    const body = document.createElement('p')
    entry.className = role === 'user' ? 'msg user' : 'msg'
    title.textContent = author || (role === 'user' ? '你' : '助手')
    body.textContent = text
    entry.append(title, body)
    for (const item of attachments) {
      const caption = document.createElement('p')
      caption.textContent = '附件：' + item.name
      entry.append(caption)
    }
    for (const file of files) {
      if (!file.url?.startsWith('/api/file?')) continue
      const link = document.createElement('a')
      link.href = file.url
      link.textContent = file.name
      entry.append(link)
    }
    log.append(entry)
    log.scrollTop = log.scrollHeight
  }

  function drawNav(selector, items, room) {
    const nav = find(selector)
    const buttons = items.map(item => {
      const button = document.createElement('button')
      button.className = 'nav'
      button.textContent = (room ? item.name : item.title) || '新会话'
      button.dataset.id = item.id
      button.classList.toggle('on', active?.id === item.id && active.room === room)
      button.onclick = () => select(item.id, room)
      return button
    })
    nav.replaceChildren(...buttons)
  }

  async function sessions() {
    const request = ++listRequest
    const data = await api('/api/sessions', { active: localStorage.getItem('wda_session_id') || '' })
    if (request !== listRequest) return
    drawNav('.sessions', data.items, false)
    createSession.disabled = false
    if (!active) await select(data.active, false)
  }

  async function groups() {
    const data = await api('/api/groups')
    drawNav('.rooms', data.items, true)
  }

  async function readGroup(target) {
    const request = ++groupRead
    const { room } = await api('/api/groups/detail', { id: target.id })
    if (active !== target || request !== groupRead) return
    find('h1').textContent = room.name
    const version = room.messages.at(-1)?.id || '-'
    if (version !== groupVersion) {
      log.replaceChildren()
      for (const m of room.messages) bubble(m.role, m.text, m.who, m.files, m.attachments)
      groupVersion = version
    }
    loaded = true
    controls()
  }

  async function select(id, room) {
    if (active) drafts.set(active.id, input.value)
    const target = { id, room }
    active = target
    input.value = drafts.get(id) || ''
    log.replaceChildren()
    report('')
    loaded = false
    groupVersion = ''
    for (const button of root.querySelectorAll('.sessions button')) {
      button.classList.toggle('on', button.dataset.id === id)
    }
    find('h1').textContent = room ? '群聊' : '对话'
    controls()
    try {
      if (room) return await readGroup(target)
      const data = await api('/api/sessions/detail', { session_id: id })
      if (active !== target) return
      localStorage.setItem('wda_session_id', id)
      find('h1').textContent = data.session.title
      for (const m of data.history) bubble(m.role, m.content)
      for (const ask of data.pending_asks || []) question(ask, id)
      loaded = true
      controls()
    } catch (err) {
      if (active === target) report(err.message)
    }
  }

  function connect() {
    const url = new URL('/ws', location.href)
    url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
    url.searchParams.set('uid', uid)
    socket = new WebSocket(url)
    socket.onopen = () => {
      if (retry) {
        if (active) void select(active.id, active.room)
        void sessions().catch(err => report(err.message))
      }
      retry = 0
      controls()
    }
    socket.onclose = () => {
      if (turn) report('连接中断。请查看会话历史，以确认上一条消息的执行结果。')
      turn = null
      controls()
      setTimeout(connect, Math.min(8000, 500 * 2 ** retry++))
    }
    socket.onmessage = ({ data }) => {
      const m = JSON.parse(data)
      if (!turn || m.reply_to !== turn.id) return
      if (m.type === 'ack' || m.type === 'progress' || m.type === 'operation') {
        turn.note = m.label || m.summary || m.text || '正在处理…'
      } else if (m.type === 'reply' || m.type === 'error') {
        if (!active.room && turn.session === active.id) {
          if (!loaded) {
            void select(active.id, false)
          } else {
            bubble('assistant', m.text, m.type === 'error' ? '错误' : '助手', m.files)
            for (const ask of [].concat(m.meta?.ask || [])) question(ask, active.id)
            const confirm = m.meta?.coding_confirmation
            if (confirm?.confirmation_id) {
              const button = document.createElement('button')
              button.textContent = '确认执行 ' + (confirm.action || '这项操作')
              button.onclick = () => {
                if (turn || !loaded) return
                input.value = '确认执行 ' + confirm.confirmation_id
                controls()
                form.requestSubmit()
              }
              log.lastElementChild.append(button)
            }
          }
        }
        turn = null
        void sessions().catch(err => report(err.message))
      }
      controls()
    }
  }

  createSession.onclick = async () => {
    createSession.disabled = true
    try {
      const data = await api('/api/sessions/create', {}, {})
      await select(data.session.id, false)
      await sessions()
    } catch (err) { report(err.message) }
    finally { createSession.disabled = false }
  }
  createGroup.onsubmit = async event => {
    event.preventDefault()
    const submit = createGroup.querySelector('button')
    submit.disabled = true
    try {
      const members = new FormData(createGroup).getAll('members')
      const { room } = await api('/api/groups/create', {}, { name: createGroup.elements.name.value.trim(), members })
      createGroup.reset()
      createGroup.closest('details').open = false
      await select(room.id, true)
      await groups()
    } catch (err) { report(err.message) }
    finally { submit.disabled = false }
  }
  input.oninput = controls
  form.onsubmit = async event => {
    event.preventDefault()
    if (send.disabled) return
    const target = active
    const text = input.value.trim()
    report('')
    try {
      if (target.room) {
        groupSending = true
        controls()
        await api('/api/groups/message', {}, { id: target.id, text })
        drafts.delete(target.id)
        if (active === target) {
          if (input.value.trim() === text) input.value = ''
          await readGroup(target)
        }
      } else {
        const next = newTurn(target.id)
        socket.send(JSON.stringify({ uid, session_id: target.id, id: next.id, text }))
        turn = next
        bubble('user', text)
        input.value = ''
      }
    } catch (err) { report(err.message) }
    finally { groupSending = false; controls() }
  }
  stop.onclick = async () => {
    if (!turn) return
    stop.disabled = true
    try { await api('/api/abort', {}, { uid, turn_id: turn.id }) }
    catch (err) { report(err.message) }
    finally { stop.disabled = false }
  }

  void sessions().catch(err => { report(err.message); createSession.disabled = false })
  void groups().catch(err => report(err.message))
  createGroup.closest('details').ontoggle = async event => {
    if (!event.target.open) return
    try {
      const { items } = await api('/api/employees')
      const members = find('.employees')
      const selected = new Set(new FormData(createGroup).getAll('members'))
      members.replaceChildren()
      for (const employee of items.filter(item => item.enabled && item.valid && item.id !== 'chief')) {
        const label = document.createElement('label')
        label.className = 'check'
        const box = document.createElement('input')
        box.type = 'checkbox'
        box.name = 'members'
        box.value = employee.id
        box.checked = selected.has(employee.id)
        label.append(box, employee.name)
        members.append(label)
      }
    } catch (err) { report(err.message) }
  }
  connect()
  async function pollGroup() {
    const target = active
    if (target?.room && !document.hidden) {
      try { await readGroup(target) }
      catch (err) { if (active === target) report(err.message) }
    }
    setTimeout(pollGroup, 3000)
  }
  setTimeout(pollGroup, 3000)
}
