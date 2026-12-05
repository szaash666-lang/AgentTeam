import assert from 'node:assert/strict'
import { test } from 'node:test'
import { mediaResultRequest, resolveMediaResult, subframeNavigationAllowed } from '../src/frame-navigation.mjs'

test('subframes may stay inert or inside the app origin, never navigate away', () => {
  assert.equal(subframeNavigationAllowed('about:srcdoc', 'http://127.0.0.1:4321'), true)
  assert.equal(subframeNavigationAllowed('about:blank', 'http://127.0.0.1:4321'), true)
  assert.equal(subframeNavigationAllowed('http://127.0.0.1:4321/settings', 'http://127.0.0.1:4321'), true)
  assert.equal(subframeNavigationAllowed('https://example.test/', 'http://127.0.0.1:4321'), false)
  assert.equal(subframeNavigationAllowed('file:///etc/passwd', 'http://127.0.0.1:4321'), false)
  assert.equal(subframeNavigationAllowed('http://127.0.0.1:4321.evil.test/', 'http://127.0.0.1:4321'), false)
})

test('only exact media result links in the AgentTeam origin get a private lookup', () => {
  const origin = 'http://127.0.0.1:4567'
  assert.equal(mediaResultRequest(origin + '/api/media/result?task_id=123&other=1#temporary', origin),
    origin + '/api/media/result?task_id=123&format=json')
  for (const path of ['/api/media/result/extra', '/api/media/result/', '/api/media/status']) {
    assert.equal(mediaResultRequest(origin + path, origin), null)
  }
  for (const href of ['https://example.test/api/media/result', 'http://127.0.0.1:4568/api/media/result',
    'http://user@127.0.0.1:4567/api/media/result', 'about:blank']) {
    assert.equal(mediaResultRequest(href, origin), null)
  }
})

test('media result resolution uses only the Electron session for a redirect-free local request', async () => {
  const request = mediaResultRequest('http://localhost:4321/api/media/result?request_id=abc', 'http://localhost:4321')
  const provider = 'https://cdn.example.test/generated.png?signature=example'
  let payload = { ok: true, url: provider }
  const session = { async fetch(url, options) {
    assert.equal(url, 'http://localhost:4321/api/media/result?request_id=abc&format=json')
    assert.equal(options.credentials, 'include')
    assert.equal(options.redirect, 'error')
    return Response.json(payload)
  } }
  assert.equal(await resolveMediaResult(session, request), provider)
  for (const value of [null, 'http://cdn.example.test/video.mp4', 'file:///tmp/result', 'https://user@cdn.example.test/file']) {
    payload = { ok: true, url: value }
    await assert.rejects(resolveMediaResult(session, request))
  }
  payload = { ok: false, url: provider }
  await assert.rejects(resolveMediaResult(session, request))
  await assert.rejects(resolveMediaResult({ fetch: () => new Response('', { status: 410 }) }, request))
})
