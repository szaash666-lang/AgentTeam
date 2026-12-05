// Runs in the Electron Host's Node process. The Python launcher resolves the
// effective listener from its own configuration and reports whether it reused one.
import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { createInterface } from 'node:readline'
import { setTimeout as delay } from 'node:timers/promises'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))

const send = (message) => new Promise((resolve, reject) => {
  if (!process.connected || process.send === undefined) { resolve(); return }
  process.send(message, (error) => { if (error) reject(error); else resolve() })
})

export function agentTeamRoot() {
  return process.env.AT_ROOT || join(here, '..', '..', '..', '内核')
}

function pythonOf(root) {
  if (process.env.WDA_PYTHON) return process.env.WDA_PYTHON
  const venv = join(root, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
  if (existsSync(venv)) return venv
  return process.platform === 'win32' ? 'python' : 'python3'
}

async function verifyListener(url) {
  const options = { signal: AbortSignal.timeout(5000), redirect: 'error' }
  const response = await fetch(new URL('/api/status', url), options)
  if (response.status === 401) {
    const auth = await fetch(new URL('/api/auth/status', url), options)
    const status = auth.ok && await auth.json()
    if (status?.ok && status.server_mode === true && status.authenticated === false) return
  } else if (response.ok && (await response.json()).channel === 'local') {
    return
  }
  throw new Error('监听端口未返回 AgentTeam 状态')
}

async function stopTree(child) {
  if (!child.pid) return
  if (process.platform === 'win32') {
    if (child.exitCode !== null || child.signalCode !== null) return
    const killer = spawn('taskkill', ['/PID', String(child.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' })
    await new Promise((resolve, reject) => {
      killer.once('error', reject)
      killer.once('close', resolve)
    })
    return
  }
  // The launcher can hand off to a venv, so its PID alone does not own the server.
  const signalGroup = (signal) => {
    try { process.kill(-child.pid, signal); return true }
    catch (error) { if (error.code === 'ESRCH') return false; throw error }
  }
  if (!signalGroup('SIGTERM')) return
  for (let i = 0; i < 30; i++) {
    if (!signalGroup(0)) return
    await delay(100)
  }
  signalGroup('SIGKILL')
}

export async function startAgentTeamHost() {
  const root = agentTeamRoot()
  const entry = join(root, '启动.py')
  if (!existsSync(entry)) throw new Error(`找不到 AgentTeam 启动入口：${entry}`)
  const stopped = Promise.withResolvers()
  let stopping = false
  const stop = () => { stopping = true; stopped.resolve() }
  const onMessage = (message) => { if (message?.type === 'shutdown') stop() }
  process.on('message', onMessage)
  process.once('disconnect', stop)
  process.once('SIGTERM', stop)

  let child, timer, reused = false
  try {
    if (process.send && !process.connected) return
    child = spawn(pythonOf(root), [entry, '--server', '--no-desktop-launcher', '--report-listener'], {
      cwd: root,
      env: { ...process.env, WDA_SHELL: 'ds-bot', WDA_SHELL_DIR: join(here, '..', '..'),
        WDA_SHELL_DIST: process.env.WDA_SHELL_DIST || join(here, '..', 'ui', 'dist') },
      stdio: ['ignore', 'pipe', 'inherit'],
      detached: process.platform !== 'win32',
      windowsHide: true,
    })
    const listener = Promise.withResolvers()
    const closed = new Promise((resolve, reject) => {
      child.once('error', reject)
      child.once('close', (code, signal) => resolve(new Error(`AgentTeam 退出了（${signal || code}）`)))
    })
    let gotRecord = false
    createInterface({ input: child.stdout }).on('line', (line) => {
      const record = /^AGENTTEAM_LISTENER (127(?:\.\d{1,3}){3}|::1) (\d+) (started|reused)$/.exec(line)
      if (!record || gotRecord) { process.stdout.write(line + '\n'); return }
      gotRecord = true
      reused = record[3] === 'reused'
      const host = record[1] === '::1' ? '[::1]' : record[1]
      listener.resolve(`http://${host}:${record[2]}/`)
    })
    const timeout = new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error('AgentTeam 启动超时')), 180000)
    })
    const result = await Promise.race([listener.promise, closed, timeout, stopped.promise])
    if (result instanceof Error) throw result
    if (result) {
      await verifyListener(result)
      if (!stopping) await send({ type: 'ready', url: result, injections: [] })
      const exit = reused ? await stopped.promise : await Promise.race([closed, stopped.promise])
      if (exit instanceof Error) throw exit
    }
  } finally {
    clearTimeout(timer)
    if (child && !reused) await stopTree(child)
    process.off('message', onMessage)
    process.off('disconnect', stop)
    process.off('SIGTERM', stop)
  }
  await send({ type: 'shutdown-complete' })
}
