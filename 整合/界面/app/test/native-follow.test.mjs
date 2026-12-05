import assert from 'node:assert/strict'
import { setImmediate } from 'node:timers/promises'
import { test } from 'node:test'
import { openFeed, openSessionFollow } from '../ui/src/api.js'

// The Node test runner gives each test file its own process.
const doc = { querySelector: () => true, cookie: '' }
Object.defineProperty(globalThis, 'document', { configurable: true, value: doc })
Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: { getItem: () => 'local-test' } })

test('kernel follow preserves retained records through rollover and drops cleared history', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  t.mock.method(globalThis, 'fetch', async path => {
    assert.match(path, /^\/api\/sessions\/detail\?uid=local-test&session_id=session_1&history_only=1$/)
    return { ok: true, json: async () => ({ history }) }
  })
  const message = (role, content) => ({ role, content })
  let history = [message('user', 'Hello')]
  const frames = []
  const handle = openSessionFollow({ sessionId: 'session_1' }, (event, data) => {
    assert.equal(event, 'frame')
    frames.push(data)
  })
  t.after(() => handle.close())
  await setImmediate()
  const first = frames.pop()
  assert.equal(first.type, 'snapshot')
  assert.equal(first.records.at(-1).event.data.content[0].text, 'Hello')
  assert.match(doc.cookie, /Path=\/api\/bot; SameSite=Strict$/)
  history = [...history, message('assistant', 'Done')]
  t.mock.timers.tick(1200)
  await setImmediate()
  const retained = frames[0].event.seq
  assert.deepEqual(frames.splice(0).map(frame => frame.event.type), ['assistant/message', 'turn/end'])
  history = [history[1], message('user', 'Again')]
  t.mock.timers.tick(1200)
  await setImmediate()
  const rolled = frames.pop()
  assert.notEqual(rolled.header.id, first.header.id)
  assert.equal(rolled.records[0].event.seq, retained)
  history = []
  t.mock.timers.tick(1200)
  await setImmediate()
  const cleared = frames.pop()
  assert.deepEqual(cleared.records, [])
  assert.notEqual(cleared.header.id, rolled.header.id)
  handle.close()
  t.mock.timers.tick(20000)
  assert.deepEqual(frames, [])
})

test('kernel room feed signals a changed room and reconnects after temporary loss', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  let stamp = 1
  let online = true
  t.mock.method(globalThis, 'fetch', async () => {
    if (!online) throw new Error('offline')
    return { ok: true, json: async () => ({ items: [{ id: 'room-1', updated_at: stamp }] }) }
  })
  const events = []
  const stop = openFeed((event, data) => events.push([event, data]))
  t.after(stop)
  await setImmediate()
  stamp++
  t.mock.timers.tick(2500)
  await setImmediate()
  assert.deepEqual(events.map(([event]) => event), ['hello', 'room', 'revision'])
  assert.deepEqual(events[1][1], { roomId: 'room-1' })
  online = false
  t.mock.timers.tick(2500)
  await setImmediate()
  online = true
  t.mock.timers.tick(5000)
  await setImmediate()
  assert.deepEqual(events.slice(-2).map(([event]) => event), ['lost', 'hello'])
})
