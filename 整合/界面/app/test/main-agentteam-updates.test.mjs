import assert from 'node:assert/strict'
import { test } from 'node:test'
import { app, state } from './helpers/fake-electron.mjs'
import { state as hostState } from './helpers/fake-host-process.mjs'
import { state as updaterState } from './helpers/fake-updater.mjs'
import { handOff, startApp, waitFor, window } from './helpers/app-harness.mjs'
import { installHooks } from './helpers/register.mjs'

await installHooks()

test('AgentTeam leaves the DS Bot update feed unused when its own feed is absent', async () => {
  delete process.env.AT_UPDATE_URL
  process.env.DS_BOT_UPDATE_URL = 'https://updates.example.invalid/standalone/'
  await startApp({ kernel: 'agentteam' })
  try {
    hostState.release()
    await waitFor(() => window() !== undefined, 'open a team window')
    await handOff()
    const win = window()
    const event = { sender: win.webContents, senderFrame: win.webContents.mainFrame }
    assert.equal(await state.ipc.get('ds-bot:app-update-state')(event), null)
    await state.ipc.get('ds-bot:app-update-check')(event)
    assert.equal(updaterState.checks, 0)
    assert.equal(updaterState.downloads, 0)
  } finally {
    app.quit()
  }
})
