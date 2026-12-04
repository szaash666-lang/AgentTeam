// Translate the kernel's bounded conversation history into DS Bot follow frames.
// A new snapshot replaces the displayed window after compaction, clearing or rollover.
import { openFeed as openDshFeed, openSessionFollow as openDshFollow } from './dsh-api.js'

export function nativeKernel() {
  return Boolean(globalThis.document?.querySelector?.('meta[name="agentteam-kernel"][content="native"]'))
}

export function ensureBrowserUid() {
  if (!nativeKernel()) return undefined
  let uid = localStorage.getItem('wda_uid')
  if (!uid || !/^[A-Za-z0-9_-]{1,64}$/.test(uid)) {
    const random = crypto.getRandomValues(new Uint32Array(3))
    uid = 'local-' + [...random].map(value => value.toString(36)).join('')
    localStorage.setItem('wda_uid', uid)
  }
  document.cookie = 'wda_ui_uid=' + uid + '; Path=/api/bot; SameSite=Strict'
  return uid
}

export async function uploadChatFile(name, data, kind, signal) {
  const query = new URLSearchParams({ uid: ensureBrowserUid() })
  const response = await fetch('/api/upload?' + query, {
    method: 'POST', signal, headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, data_b64: data, stage: kind }),
  })
  const result = await response.json()
  if (!response.ok || !result.ok) throw new Error(result.detail || '附件上传失败')
  return result
}

async function read(path, params, signal) {
  const query = new URLSearchParams({ uid: ensureBrowserUid(), ...params })
  const response = await fetch(path + '?' + query, { signal, cache: 'no-store' })
  if (!response.ok) {
    const data = await response.json().catch(() => ({}))
    throw Object.assign(new Error(data.detail || response.statusText), { status: response.status })
  }
  return response.json()
}

function poll(work, onError, interval) {
  let generation = 0
  let timer
  let request
  let closed = false
  async function run(id, failures = 0) {
    request = new AbortController()
    const current = () => id === generation && !closed
    try {
      await work(request.signal, current)
      failures = 0
    } catch (error) {
      if (!current()) return
      if (onError(error) === false) return
      failures++
    }
    if (current()) timer = setTimeout(() => run(id, failures), Math.min(15000, interval * (2 ** Math.min(failures, 4))))
  }
  const cancel = () => {
    generation++
    clearTimeout(timer)
    request?.abort()
  }
  const reopen = () => {
    if (closed) return
    cancel()
    void run(generation)
  }
  reopen()
  return { close() { closed = true; cancel() }, reopen }
}

let nextWindow = 0

export function openSessionFollow(request, onEvent) {
  if (!nativeKernel()) return openDshFollow(request, onEvent)
  const { sessionId } = request
  let previous = null
  let records = []
  let nextSeq = 0
  let turn = 0
  let header
  let forceOpening = true
  const isRoom = sessionId.startsWith('room-')
  const handle = poll(async (signal, current) => {
    const data = isRoom
      ? await read('/api/groups/detail', { id: sessionId }, signal)
      : await read('/api/sessions/detail', { session_id: sessionId, history_only: '1' }, signal)
    if (!current()) return
    const history = isRoom ? data.room.messages : data.history
    const rows = history.filter(message => message.role === 'user' || message.role === 'assistant').map(message => ({
      key: message.id || null,
      role: message.role,
      text: message.content ?? message.text ?? '',
      time: message.at ? Math.round(message.at * 1000) : undefined,
    }))
    const same = (row, other) => row.key === other.key && row.role === other.role && row.text === other.text
    const appended = previous !== null && previous.length <= rows.length
      && previous.every((row, i) => same(row, rows[i]))
    let from = appended ? previous.length : 0
    if (!appended) {
      // Keep the sequence numbers of the retained messages when a bounded
      // window rolls. User confirmation uses those numbers to detect replay.
      if (previous) {
        for (let overlap = Math.min(previous.length, rows.length); overlap > 0; overlap--) {
          if (previous.slice(-overlap).every((row, i) => same(row, rows[i]))) {
            from = overlap
            break
          }
        }
      }
      // SessionLog joins snapshots with equal header ids. A different id is
      // necessary even for an empty replacement window after "clear".
      header = { id: sessionId + '/' + (++nextWindow) }
      // Each row contributes two records (turn boundary and the message).
      records = from ? records.slice(-2 * from) : []
      turn = records.at(-1)?.event.data.turn ?? 0
    }
    const additions = []
    const add = (type, eventData, time) => {
      additions.push({ type: 'event', event: { seq: nextSeq++, type, time, data: eventData } })
    }
    for (const row of rows.slice(from)) {
      const time = row.time ?? (previous ? Date.now() : undefined)
      const content = [{ type: 'text', text: row.text }]
      if (row.role === 'user') {
        turn++
        add('turn/start', { turn }, time)
        add('user/message', { turn, source: { kind: 'user' }, content }, time)
      } else if (row.role === 'assistant') {
        add('assistant/message', { turn, step: 1, message: { content } }, time)
        add('turn/end', { turn }, time)
      }
    }
    records.push(...additions)
    previous = rows
    if (forceOpening || !appended) {
      forceOpening = false
      onEvent('frame', { type: 'snapshot', header, records: records.slice(), hasMore: false, cursor: nextSeq - 1 })
    } else {
      for (const frame of additions) onEvent('frame', frame)
    }
  }, error => {
    if ([400, 403, 404].includes(error.status)) {
      const code = error.status === 404 ? 'bot/not-found' : error.status === 403 ? 'bot/refused' : 'bot/invalid'
      onEvent('error', { code, message: error.message })
      return false
    }
    onEvent('lost', {})
  }, 1200)
  return { close: handle.close, reopen() { forceOpening = true; handle.reopen() } }
}

export function openFeed(onEvent) {
  if (!nativeKernel()) return openDshFeed(onEvent)
  let rooms
  let connected = false
  const handle = poll(async (signal, current) => {
    const { items } = await read('/api/groups', { summary: '1' }, signal)
    if (!current()) return
    const latest = new Map(items.map(room => [room.id, room.updated_at]))
    if (!connected) onEvent('hello', { resumed: false })
    if (rooms) {
      let changed = rooms.size !== latest.size
      for (const [roomId, stamp] of latest) {
        if (rooms.get(roomId) !== stamp) {
          changed = true
          onEvent('room', { roomId })
        }
      }
      if (changed) onEvent('revision', {})
    }
    rooms = latest
    connected = true
  }, () => { connected = false; onEvent('lost', {}) }, 2500)
  return handle.close
}
