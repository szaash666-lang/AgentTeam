// Settings → 知乎：Access Secret 配置、CLI 状态与连接测试。
//
// 这一页原来接的是「本地 API 网关」（17830 上的 HTTP/SSE/MCP/OpenAI 兼容服务），
// 但那套后端从来没有实现过：状态里没有 host/baseUrl 等字段，组件一读就抛错，
// 用户看到的是「这个视图无法显示」。这里整页换成为真正存在的知乎能力做配置。
import { createElement as h, useCallback, useEffect, useState } from 'react'
import { dateLocale, t } from './i18n.js'

const PORTAL = 'https://developer.zhihu.com/profile'

//: 状态兜底。后端缺字段时不能让页面崩 —— 这正是上一版的问题。
const EMPTY = {
  installed: false,
  binary: '',
  configured: false,
  unreadable: false,
  savedAt: 0,
  tail: '',
  environmentSet: false,
}

function statusText(state) {
  if (state.unreadable) return t('Saved but cannot be decrypted. Clear it and enter it again.')
  if (state.configured) return t('Saved')
  if (state.environmentSet) return t('Using ZHIHU_ACCESS_SECRET from the environment')
  return t('Not configured')
}

function maskOf(state) {
  if (!state.configured) return ''
  return state.tail ? `••••••••${state.tail}` : '••••••••'
}

function timeText(ms) {
  if (!ms) return ''
  try {
    return new Date(ms).toLocaleString(dateLocale())
  } catch {
    return ''
  }
}

export function ZhihuPage({ roster, actions, Section, Row }) {
  const initial = (roster?.zhihu && typeof roster.zhihu === 'object') ? { ...EMPTY, ...roster.zhihu } : EMPTY
  const [state, setState] = useState(initial)
  const [secret, setSecret] = useState('')
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState(null) // {ok, message}
  const [error, setError] = useState('')

  useEffect(() => {
    if (roster?.zhihu && typeof roster.zhihu === 'object') {
      setState(prev => ({ ...prev, ...roster.zhihu }))
    }
  }, [roster?.zhihu])

  const run = useCallback(task => {
    setBusy(true)
    setError('')
    return task
      .catch(failure => {
        setError(failure?.message ?? String(failure))
        return null
      })
      .finally(() => setBusy(false))
  }, [])

  const save = useCallback(() => {
    const value = secret.trim()
    if (!value || busy) return
    void run(actions.zhihuSave(value)).then(res => {
      if (!res) return
      setSecret('')
      if (res.status) setState(prev => ({ ...prev, ...res.status }))
      setResult({ ok: res.verified === true, message: res.message || '' })
    })
  }, [actions, busy, run, secret])

  const verify = useCallback(() => {
    if (busy) return
    void run(actions.zhihuVerify()).then(res => {
      if (!res) return
      if (res.status) setState(prev => ({ ...prev, ...res.status }))
      setResult({ ok: res.verified === true, message: res.message || '' })
    })
  }, [actions, busy, run])

  const clear = useCallback(() => {
    if (busy) return
    void run(actions.zhihuClear()).then(res => {
      if (!res) return
      if (res.status) setState(prev => ({ ...prev, ...res.status }))
      setResult(null)
    })
  }, [actions, busy, run])

  const installCli = useCallback(() => {
    if (busy) return
    void run(actions.zhihuInstall()).then(res => {
      if (!res) return
      if (res.status) setState(prev => ({ ...prev, ...res.status }))
      setResult({ ok: res.installed === true, message: res.message || '' })
    })
  }, [actions, busy, run])

  const resultBanner = result
    ? h('div', { className: `bt-set-note ${result.ok ? 'is-ok' : 'is-warn'}`, role: 'status' },
      h('strong', null, result.ok ? t('Connection works') : t('Connection failed')),
      result.message ? h('span', null, ' · ' + result.message) : null)
    : null

  return h('div', { className: 'bt-set-page' },

    // ------------------------------------------------ CLI 运行环境
    h(Section, { title: t('Zhihu CLI') },
      h(Row, {
        label: t('Runtime'),
        hint: state.installed
          ? t('Installed and ready.')
          : t('Not installed yet. Download it here, or run 装环境.py.'),
      },
        state.installed
          ? h('span', { className: 'bt-set-badge is-on' }, t('Installed'))
          : h('button', {
            type: 'button', className: 'bt-soft bt-soft-sm', disabled: busy, onClick: installCli,
          }, busy ? t('Downloading…') : t('Download and install'))),
      state.installed && state.binary
        ? h(Row, { label: t('Binary') }, h('code', { className: 'bt-set-code' }, state.binary))
        : null),

    // ------------------------------------------------ 凭证
    h(Section, { title: t('Access Secret') },
      h(Row, { label: t('Status'), hint: timeText(state.savedAt) ? maskOf(state) + ' · ' + timeText(state.savedAt) : maskOf(state) },
        h('span', { className: `bt-set-badge ${state.configured ? 'is-on' : ''}` }, statusText(state))),

      state.unreadable
        ? h(Row, {
          label: t('Cannot decrypt'),
          hint: t('The local key changed, so the saved secret cannot be read. Clear it and enter it again.'),
        }, h('button', { type: 'button', className: 'bt-soft bt-soft-sm', disabled: busy, onClick: clear }, t('Clear')))
        : null,

      !state.configured || state.unreadable
        ? h(Row, {
          label: t('Paste Access Secret'),
          hint: t('Create one at {url}. It is stored encrypted on this machine and never shown again.', { url: PORTAL }),
        },
          h('div', { className: 'bt-set-inline' },
            h('input', {
              type: 'password',
              className: 'bt-input',
              'aria-label': t('Paste Access Secret'),
              placeholder: t('Access Secret placeholder'),
              value: secret,
              autoComplete: 'off',
              spellCheck: false,
              disabled: busy,
              onChange: event => setSecret(event.target.value),
              onKeyDown: event => { if (event.key === 'Enter') save() },
            }),
            h('button', {
              type: 'button', className: 'bt-soft bt-soft-sm', disabled: busy || !secret.trim(), onClick: save,
            }, busy ? t('Saving…') : t('Save and test'))))
        : h(Row, { label: t('Saved secret'), hint: t('Stored encrypted. Re-test after changing quota or account.') },
          h('div', { className: 'bt-set-inline' },
            h('button', { type: 'button', className: 'bt-soft bt-soft-sm', disabled: busy, onClick: verify },
              busy ? t('Testing…') : t('Test connection')),
            h('button', { type: 'button', className: 'bt-soft bt-soft-sm', disabled: busy, onClick: clear }, t('Clear')))),

      resultBanner,
      error ? h('div', { className: 'bt-set-note is-warn', role: 'alert' }, error) : null),

    // ------------------------------------------------ 用法
    h(Section, { title: t('How to use') },
      h(Row, {
        label: t('Search Zhihu'),
        hint: t('Type this in the main chat. Summaries are not full text — open the link before citing.'),
      }, h('code', { className: 'bt-set-code' }, t('Search Zhihu command'))),
      h(Row, {
        label: t('Trending'),
        hint: t('What people are reading now. Popularity is not fact-checking.'),
      }, h('code', { className: 'bt-set-code' }, '知乎热榜')),
      h(Row, {
        label: t('Direct answer'),
        hint: t('Uses your open-platform quota, so it only runs when you ask for it explicitly.'),
      }, h('code', { className: 'bt-set-code' }, t('Direct answer command')))))
}
