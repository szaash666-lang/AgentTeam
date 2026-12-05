// A sandboxed srcdoc preview is the only subframe the shell expects to stay on an
// inert document. App-owned loopback frames may navigate inside the app origin;
// everything else a subframe tries to reach is stopped rather than opened anywhere.
export function subframeNavigationAllowed(url, origin) {
  if (url === 'about:blank' || url === 'about:srcdoc') return true
  return typeof origin === 'string' && origin !== '' && url.startsWith(`${origin}/`)
}

// Only these links require the AgentTeam window's private media-owner cookie.
export function mediaResultRequest(href, origin) {
  let target
  try { target = new URL(href) } catch { return null }
  if (target.origin !== origin || target.pathname !== '/api/media/result' || target.username || target.password) return null
  const request = new URL('/api/media/result', origin)
  for (const key of ['task_id', 'request_id']) {
    if (target.searchParams.has(key)) request.searchParams.set(key, target.searchParams.get(key))
  }
  request.searchParams.set('format', 'json')
  return request.href
}

export async function resolveMediaResult(session, request) {
  const response = await session.fetch(request, {
    credentials: 'include', redirect: 'error', cache: 'no-store',
    headers: { Accept: 'application/json' }, signal: AbortSignal.timeout(30_000),
  })
  if (!response.ok) throw new Error('Media lookup failed')
  const data = await response.json()
  const target = data?.ok === true && typeof data.url === 'string' ? new URL(data.url) : null
  if (!target || target.protocol !== 'https:' || target.username || target.password) throw new Error('Invalid media location')
  return target.href
}
