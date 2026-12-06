// Settings → Plugins: 当前项目真实的插件模型。
// 三种 kind（prompt / code / mcp）、开关、按来源安装技能、卸载、添加 MCP 服务。
// 没有「槽位」「工具前缀」「插件注册表」「浏览器舞台」——那些后端从来不存在。
import { createElement as h, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Switch } from './bot-settings.js'
import { ExtensionsClusterMark, PluginMark } from './plugin-marks.js'
import { isBlockedEngineBundle } from '../shared/engine-bundles.js'
import {
  ChevronLeftIcon, ChevronRightIcon,
  PlusIcon, SearchIcon, SpinnerIcon, TrashIcon,
} from './icons.js'
import { Segmented } from './motion.js'
import { hostText, language, t } from './i18n.js'
import { DelayedLoading } from './delayed-loading.js'

const PREVIEW_COUNT = 6

const CATEGORIES = [
  ['all', 'All'],
  ['tools', 'Tools'],
  ['productivity', 'Productivity'],
  ['dev', 'Developer'],
  ['data', 'Data'],
  ['other', 'Other'],
]

function isHiddenEngineBundle(plugin, { ownWindow = false } = {}) {
  if (plugin.sourceId === 'installed' && !plugin.installed && !plugin.error && !plugin.enabled) return true
  const pkg = String(plugin.packageName ?? (String(plugin.id ?? '').startsWith('dsh:') ? String(plugin.id).slice(4) : '')).trim()
  if (!pkg) return false
  return isBlockedEngineBundle(pkg, { desktop: ownWindow, enabled: Boolean(plugin.enabled || plugin.active || plugin.error) })
}

function safeExternalUrl(raw) {
  if (typeof raw !== 'string') return null
  const text = raw.trim()
  if (!text) return null
  try {
    const parsed = new URL(text)
    if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return null
    return parsed.toString()
  } catch {
    return null
  }
}

function localizedField(plugin, field) {
  const lang = String(language?.() ?? 'en').toLowerCase()
  const locales = plugin.locales
  if (locales && typeof locales === 'object') {
    const exact = locales[lang]?.[field]
    if (exact) return exact
    const base = lang.split('-')[0]
    const primary = locales[base]?.[field]
    if (primary) return primary
  }
  return plugin[field] ?? ''
}

function pluginKindLabel(kind) {
  if (kind === 'builtin') return t('Built-in')
  if (kind === 'mcp') return 'MCP'
  if (kind === 'provider') return t('Native')
  return 'DSH'
}

function pluginMatches(plugin, query, category) {
  if (category !== 'all' && plugin.category !== category) return false
  const q = query.trim().toLowerCase()
  if (!q) return true
  const haystack = [
    plugin.id,
    plugin.name,
    plugin.description,
    localizedField(plugin, 'name'),
    localizedField(plugin, 'description'),
    plugin.packageName,
    plugin.author,
    ...(plugin.tags ?? []),
  ].filter(Boolean).join(' ').toLowerCase()
  return haystack.includes(q)
}

function parseKeyValueLines(text) {
  const out = {}
  for (const rawLine of String(text ?? '').split('\n')) {
    const line = rawLine.trim()
    if (!line) continue
    const sep = line.indexOf('=')
    const colon = line.indexOf(':')
    const idx = sep !== -1 && (colon === -1 || sep < colon) ? sep : colon
    if (idx <= 0) continue
    const key = line.slice(0, idx).trim()
    const val = line.slice(idx + 1).trim()
    if (key) out[key] = val
  }
  return out
}

// Plays one sweep + icon pop when a plugin transitions from inactive → active,
// matching Connectors' useJustConnected. Plugins that load already active stay still.
function useJustActivated(active) {
  const last = useRef(active)
  const [fresh, setFresh] = useState(false)
  useEffect(() => {
    const was = last.current
    last.current = active
    if (!active) {
      setFresh(false)
      return undefined
    }
    if (was) return undefined
    setFresh(true)
    const timer = setTimeout(() => setFresh(false), 1100)
    if (typeof timer === 'object' && timer?.unref) timer.unref()
    return () => clearTimeout(timer)
  }, [active])
  return fresh
}

function PluginIcon({ plugin, size = 36 }) {
  return h('span', {
    className: 'bt-plg-icon',
    style: size === 36 ? undefined : { width: size, height: size },
    'aria-hidden': true,
  }, h(PluginMark, { plugin }))
}

function RefreshGlyph({ spinning }) {
  if (spinning) return h(SpinnerIcon)
  return h('svg', { width: 15, height: 15, viewBox: '0 0 20 20', fill: 'none', stroke: 'currentColor', strokeWidth: 1.6, strokeLinecap: 'round', strokeLinejoin: 'round', 'aria-hidden': true },
    h('path', { d: 'M16 10a6 6 0 1 1-1.76-4.24L16 7.5' }),
    h('path', { d: 'M16 3.5v4h-4' }))
}

function Subview({ title, onBack, end = null, children }) {
  return h('div', { className: 'bt-plg-subview' },
    h('div', { className: 'bt-plg-sub-head' },
      h('button', { type: 'button', className: 'bt-icon-btn', 'aria-label': t('Back'), onClick: onBack }, h(ChevronLeftIcon)),
      h('h3', null, title),
      end ? h('div', { className: 'bt-plg-sub-end' }, end) : null),
    children)
}

function PluginAction({ plugin, busyId, readOnly, onToggle }) {
  const name = localizedField(plugin, 'name') || plugin.name || plugin.id
  const isBusy = busyId === plugin.id
  // 只禁「有操作在跑」这一种情况：readOnly（只读窗口）另算。
  const disabled = readOnly || busyId !== null
  const busyLabel = isBusy ? t('Saving…') : null

  // 内置能力不给开关：关掉主流程就没有落点了（代码/聊天/办公）。
  // 内置「技能」可以关，所以判据是 disableable 而不是 builtin。
  if (plugin.disableable === false) {
    return h('span', { className: 'bt-plg-btn bt-plg-btn-done' }, t('Built-in'))
  }

  return h(Switch, {
    on: plugin.enabled === true,
    label: name,
    disabled,
    onChange: next => onToggle(plugin.id, next),
    ...(busyLabel ? { 'aria-label': `${name} — ${busyLabel}` } : {}),
  })
}

function PluginTile({ plugin, busyId, readOnly, onOpen, onInstall, onToggle }) {
  const name = localizedField(plugin, 'name') || plugin.name || plugin.id
  const desc = localizedField(plugin, 'description') || plugin.description || ''
  const isActive = plugin.enabled === true
  const fresh = useJustActivated(isActive)
  const subtitle = plugin.error ? hostText(plugin.error) : desc

  return h('div', {
    className: 'bt-plg-tile',
    'data-active': isActive ? '' : undefined,
    'data-fresh': fresh ? '' : undefined,
    'data-error': plugin.error ? '' : undefined,
  },
  h('button', {
    type: 'button',
    className: 'bt-plg-main',
    onClick: () => onOpen(plugin.id),
  },
  h(PluginIcon, { plugin }),
  h('span', { className: 'bt-plg-text' },
    h('span', { className: 'bt-plg-name' },
      h('span', { className: 'bt-plg-label' }, name),
      // 只标两种真实存在的：内置 vs 装进来的。
      plugin.builtin ? h('span', { className: 'bt-tag' }, t('Built-in')) : null),
    subtitle ? h('span', { className: 'bt-plg-sub' }, subtitle) : null)),
  h(PluginAction, { plugin, busyId, readOnly, onToggle }))
}

function PluginDetailView({ plugin, busyId, readOnly, onBack, onInstall, onToggle, onRemove, Section, Row }) {
  const [confirmRemove, setConfirmRemove] = useState(false)
  const name = localizedField(plugin, 'name') || plugin.name || plugin.id
  const desc = localizedField(plugin, 'description') || plugin.description || ''
  const disabled = readOnly || busyId !== null
  const homepageUrl = safeExternalUrl(plugin.homepage)
  const repoUrl = safeExternalUrl(plugin.repository)

  const metaParts = [
    pluginKindLabel(plugin.kind),
    plugin.version ? `v${plugin.version}` : null,
    plugin.author || null,
  ].filter(Boolean).join(' · ')

  const hasDetailRows = Boolean(
    plugin.path
    || plugin.version
    || homepageUrl
    || repoUrl
    || plugin.permissions?.length
    || (plugin.disableable !== false),
  )

  const isActive = plugin.enabled === true

  return h(Subview, { title: name, onBack },
    h('div', { className: 'bt-set-card bt-plg-detail-hero' },
      h('div', { className: 'bt-plg-detail-top', 'data-active': isActive ? '' : undefined },
        h(PluginIcon, { plugin, size: 44 }),
        h('div', { className: 'bt-plg-detail-title' },
          h('span', { className: 'bt-plg-detail-name' }, name),
          metaParts ? h('span', { className: 'bt-plg-detail-meta' }, metaParts) : null),
        h(PluginAction, { plugin, busyId, readOnly, onToggle })),
      plugin.error ? h('div', { className: 'bt-plg-detail-err', role: 'alert' }, hostText(plugin.error)) : null),
    desc ? h('p', { className: 'bt-plg-about' }, desc) : null,
    hasDetailRows
      ? h(Section, { title: t('Details') },
        plugin.path ? h(Row, { label: t('Location') }, h('code', { className: 'bt-plg-code' }, plugin.path)) : null,
        plugin.permissions?.length ? h(Row, { label: t('Permissions') }, h('code', { className: 'bt-plg-code' }, plugin.permissions.join(', '))) : null,
        plugin.triggers?.length ? h(Row, { label: t('Triggers') }, h('code', { className: 'bt-plg-code' }, plugin.triggers.join(', '))) : null,
        homepageUrl ? h(Row, { label: t('Homepage') }, h('a', { className: 'bt-plg-link', href: homepageUrl, target: '_blank', rel: 'noopener noreferrer' }, homepageUrl)) : null,
        repoUrl && repoUrl !== homepageUrl ? h(Row, { label: t('Repository') }, h('a', { className: 'bt-plg-link', href: repoUrl, target: '_blank', rel: 'noopener noreferrer' }, repoUrl)) : null,
        plugin.disableable !== false
          ? h('div', { className: 'bt-plg-detail-foot' },
            confirmRemove
              ? h('span', { className: 'bt-plg-confirm' },
                h('button', { type: 'button', className: 'bt-soft bt-soft-sm', onClick: () => setConfirmRemove(false) }, t('Cancel')),
                h('button', {
                  type: 'button',
                  className: 'bt-soft bt-soft-sm bt-danger-btn',
                  disabled,
                  onClick: () => { setConfirmRemove(false); onRemove(plugin.id) },
                }, t('Confirm remove')))
              : h('button', {
                type: 'button',
                className: 'bt-soft bt-soft-sm bt-with-icon',
                disabled,
                onClick: () => setConfirmRemove(true),
              }, h(TrashIcon), t('Remove')))
          : h('div', { className: 'bt-plg-detail-foot' },
            h('span', { className: 'bt-plg-note' }, t('Built-in capability: can only be switched off, not removed.'))))
      : null)
}

function AddCustomSection({ view, busy, readOnly, onBack, onInstallDirect, onMcpAdd, Section, Row }) {
  const [spec, setSpec] = useState('')
  const [subdir, setSubdir] = useState('')

  const [mcpName, setMcpName] = useState('')
  const [transport, setTransport] = useState('stdio')
  const [command, setCommand] = useState('')
  const [args, setArgs] = useState('')
  const [url, setUrl] = useState('')

  const [localError, setLocalError] = useState('')
  const disabled = readOnly || busy || !view

  const submitInstall = async (event) => {
    event.preventDefault()
    if (disabled) return
    setLocalError('')
    const cleanSpec = spec.trim()
    if (!cleanSpec) {
      setLocalError(t('Enter a GitHub repository, a download link, or a local directory.'))
      return
    }
    try {
      await onInstallDirect({ spec: cleanSpec, ...(subdir.trim() ? { subdir: subdir.trim() } : {}) })
      setSpec('')
      setSubdir('')
    } catch (error) {
      setLocalError(hostText(error?.message ?? String(error)))
    }
  }

  const submitMcp = async (event) => {
    event.preventDefault()
    if (disabled) return
    setLocalError('')
    const name = mcpName.trim()
    if (!name) {
      setLocalError(t('Give this MCP server a name.'))
      return
    }
    if (transport === 'stdio' && !command.trim()) {
      setLocalError(t('A command is required for stdio servers, for example npx.'))
      return
    }
    if (transport === 'http' && !/^https?:\/\//i.test(url.trim())) {
      setLocalError(t('An http(s) URL is required for HTTP servers.'))
      return
    }
    try {
      await onMcpAdd({
        name,
        transport,
        ...(transport === 'stdio'
          ? { command: command.trim(), args: args.trim() }
          : { url: url.trim() }),
      })
      setMcpName('')
      setCommand('')
      setArgs('')
      setUrl('')
    } catch (error) {
      setLocalError(hostText(error?.message ?? String(error)))
    }
  }

  return h(Subview, { title: t('Add plugin'), onBack },
    localError ? h('div', { className: 'bt-error', role: 'alert' }, localError) : null,

    h(Section, { title: t('Install a skill') },
      h('form', { className: 'bt-plg-form', onSubmit: submitInstall },
        h(Row, {
          label: t('Source'),
          hint: t('GitHub repository, a zip/tar.gz download link, or a local directory holding SKILL.md.'),
        },
          h('input', {
            className: 'bt-input bt-plg-field',
            type: 'text',
            'aria-label': t('Source'),
            disabled,
            value: spec,
            placeholder: 'https://github.com/owner/repo',
            onChange: e => setSpec(e.target.value),
          })),
        h(Row, {
          label: t('Subdirectory'),
          hint: t('Optional. Use it when the skill lives in a subfolder of the repository.'),
        },
          h('input', {
            className: 'bt-input bt-plg-field',
            type: 'text',
            'aria-label': t('Subdirectory'),
            disabled,
            value: subdir,
            placeholder: 'skills/my-skill',
            onChange: e => setSubdir(e.target.value),
          })),
        h('div', { className: 'bt-browser-form-foot' },
          h('button', { type: 'submit', className: 'bt-send bt-soft-sm bt-with-icon', disabled: disabled || !spec.trim() },
            h(PlusIcon), busy ? t('Installing…') : t('Install'))))),

    h(Section, { title: t('Add an MCP server') },
      h('form', { className: 'bt-plg-form', onSubmit: submitMcp },
        h(Row, { label: t('Name'), hint: t('Letters, digits, underscore, dot and dash only.') },
          h('input', {
            className: 'bt-input bt-plg-field',
            type: 'text',
            'aria-label': t('Name'),
            disabled,
            value: mcpName,
            placeholder: 'playwright',
            onChange: e => setMcpName(e.target.value),
          })),
        h(Row, { label: t('Transport') },
          h(Segmented, { label: t('Transport'), value: transport },
            [['stdio', t('stdio')], ['http', t('HTTP')]].map(([id, label]) => h('button', {
              key: id, type: 'button', 'aria-pressed': transport === id, disabled,
              onClick: () => setTransport(id),
            }, label)))),
        transport === 'stdio'
          ? [
            h(Row, { key: 'cmd', label: t('Command'), hint: t('The executable that starts the server.') },
              h('input', { className: 'bt-input bt-plg-field', type: 'text', 'aria-label': t('Command'), disabled, value: command, placeholder: 'npx', onChange: e => setCommand(e.target.value) })),
            h(Row, { key: 'args', label: t('Arguments'), hint: t('Space separated.') },
              h('input', { className: 'bt-input bt-plg-field', type: 'text', 'aria-label': t('Arguments'), disabled, value: args, placeholder: '-y @playwright/mcp@latest', onChange: e => setArgs(e.target.value) })),
          ]
          : h(Row, { key: 'url', label: t('Server URL') },
            h('input', { className: 'bt-input bt-plg-field', type: 'url', 'aria-label': t('Server URL'), disabled, value: url, placeholder: 'https://example.com/mcp', onChange: e => setUrl(e.target.value) })),
        h(Row, {
          label: t('What it enables'),
          hint: t('MCP servers are external processes. They stay off until switched on in the list above.'),
        }, null),
        h('div', { className: 'bt-browser-form-foot' },
          h('button', { type: 'submit', className: 'bt-send bt-soft-sm bt-with-icon', disabled: disabled || !mcpName.trim() },
            h(PlusIcon), t('Add'))))))

}

function InstalledSummary({ plugins, count, onClick }) {
  if (count === 0) return null
  return h('button', { type: 'button', className: 'bt-plg-summary', onClick },
    h('span', { className: 'bt-plg-stack', 'aria-hidden': true },
      plugins.slice(0, 3).map(p => h(PluginIcon, { key: p.id, plugin: p, size: 22 }))),
    t('{count} installed', { count }),
    h(ChevronRightIcon))
}

export function PluginsPage({ roster, actions, Section, Row, initialFilter = null, openEnginePlugins = null, engineDiagnostics = null, ownWindow = Boolean(globalThis.dsBotApp), viewCache }) {
  const [view, setView] = useState(() => viewCache?.current ?? null)
  const [loading, setLoading] = useState(view === null)
  const [error, setError] = useState('')
  const [pendingApproval, setPendingApproval] = useState(null)
  const [subview, setSubview] = useState(null) // null | 'add' | 'installed' | { plugin: id }
  const [category, setCategory] = useState(initialFilter === 'browser' ? 'browser' : 'all')
  const [showAllDiscover, setShowAllDiscover] = useState(false)
  const [query, setQuery] = useState('')
  const [busyId, setBusyId] = useState(null)
  const [refreshing, setRefreshing] = useState(false)
  const aliveRef = useRef(true)
  const seqRef = useRef(0)
  const busySeqRef = useRef(0)
  const hasViewRef = useRef(view !== null)
  const busyRef = useRef(false)
  busyRef.current = busyId !== null
  const readOnly = Boolean(roster?.readOnly)
  const livePluginsKey = JSON.stringify(roster?.plugins ?? null)
  const lastLiveKeyRef = useRef(livePluginsKey)
  const receiveView = useCallback((next) => {
    hasViewRef.current = true
    if (viewCache) viewCache.current = next
    setView(next)
  }, [viewCache])

  useEffect(() => {
    aliveRef.current = true
    return () => { aliveRef.current = false }
  }, [])

  useEffect(() => {
    if (initialFilter === 'browser') {
      setCategory('browser')
      setSubview(null)
    }
  }, [initialFilter])

  const load = useCallback((refresh = false, { keepError = false } = {}) => {
    if (!actions.pluginsList) {
      setLoading(false)
      return Promise.resolve()
    }
    const seq = ++seqRef.current
    if (refresh) setRefreshing(true)
    else if (!hasViewRef.current) setLoading(true)
    if (!keepError) setError('')
    return Promise.resolve(refresh && actions.pluginsCatalogRefresh ? actions.pluginsCatalogRefresh() : actions.pluginsList(refresh))
      .then((next) => {
        if (!aliveRef.current || seq !== seqRef.current) return
        if (next) receiveView(next)
      })
      .catch((failure) => {
        if (!aliveRef.current || seq !== seqRef.current) return
        setError(hostText(failure?.message ?? String(failure)))
      })
      .finally(() => {
        if (!aliveRef.current || seq !== seqRef.current) return
        setLoading(false)
        setRefreshing(false)
      })
  }, [actions, receiveView])

  useEffect(() => { void load(false) }, [load])

  // Refresh the detailed plugin view if another window updates live plugin state while open.
  useEffect(() => {
    if (lastLiveKeyRef.current === livePluginsKey) return
    lastLiveKeyRef.current = livePluginsKey
    if (hasViewRef.current && !busyRef.current) void load(false)
  }, [livePluginsKey, load])

  const exec = (id, promise, { onError } = {}) => {
    const seq = ++seqRef.current
    const busySeq = ++busySeqRef.current
    setBusyId(id)
    setError('')
    return Promise.resolve(promise)
      .then((res) => {
        if (!aliveRef.current || seq !== seqRef.current) return res
        const nextView = res?.view ?? (res?.plugins ? res : null)
        if (nextView) {
          receiveView(nextView)
        } else {
          return load(false).then(() => res)
        }
        return res
      })
      .catch((failure) => {
        if (!aliveRef.current || seq !== seqRef.current) throw failure
        const handled = onError?.(failure) === true
        if (!handled) setError(hostText(failure?.message ?? String(failure)))
        throw failure
      })
      .finally(() => {
        if (aliveRef.current && busySeq === busySeqRef.current) setBusyId(null)
      })
  }

  const runInstall = (body, busyKey) => exec(busyKey, actions.pluginsInstall(body), {
    onError(failure) {
      const pending = failure?.details?.pendingBuilds
      if (Array.isArray(pending) && pending.length > 0) {
        setPendingApproval({ body, busyKey, packages: pending })
        return true
      }
      return false
    },
  }).then((res) => {
    if (aliveRef.current) setPendingApproval(null)
    return res
  })

  const handleInstall = (plugin) => { void runInstall({ id: plugin.id, spec: plugin.installSpec }, plugin.id).catch(() => {}) }
  const handleApproveBuilds = () => {
    if (!pendingApproval) return
    const { body, busyKey, packages } = pendingApproval
    void runInstall({ ...body, approvedBuilds: packages }, busyKey).catch(() => {})
  }
  const handleToggle = (id, enabled) => {
    void exec(id, actions.pluginsToggle(id, enabled)).catch(() => { void load(false, { keepError: true }) })
  }
  const handleMcpAdd = async (body) => {
    const res = await actions.pluginsMcpAdd(body)
    await load(false, { keepError: true })
    return res
  }
  const handleRemove = (id) => {
    void exec(id, actions.pluginsRemove(id)).then(() => {
      if (aliveRef.current && subview?.plugin === id) setSubview(null)
    }, () => {})
  }
  const handleRetry = () => { void exec('retry', actions.pluginsRetry()).catch(() => {}) }

  const plugins = useMemo(
    () => (view?.plugins ?? []).filter(p => !isHiddenEngineBundle(p, { ownWindow })),
    [view, ownWindow],
  )
  const catalogErrors = (view?.catalog?.errors ?? []).filter(e => e.sourceId !== 'official' || !view?.catalog?.offline)

  // 只显示真正有插件的分类。
  const availableCategories = useMemo(() => {
    const present = new Set(['all'])
    for (const p of plugins) {
      if (p.category) present.add(p.category)
    }
    return CATEGORIES.filter(([id]) => present.has(id))
  }, [plugins])

  const installedAll = useMemo(() => plugins.filter(p => p.enabled), [plugins])
  const activeInstalledIcons = installedAll

  const filtered = useMemo(
    () => plugins.filter(p => pluginMatches(p, query, category)),
    [plugins, query, category],
  )

  const generalInstalled = useMemo(() => filtered.filter(p => p.enabled), [filtered])
  const generalDiscover = useMemo(() => filtered.filter(p => !p.enabled), [filtered])

  const banners = [
    readOnly ? h('div', { key: 'ro', className: 'bt-plg-banner', 'data-tone': 'warn', role: 'status' },
      h('span', null, hostText(roster.readOnly))) : null,
    error ? h('div', { key: 'err', className: 'bt-error', role: 'alert' }, error) : null,
    pendingApproval ? h('div', { key: 'approval', className: 'bt-plg-banner', 'data-tone': 'warn', role: 'alert' },
      h('span', null, t('Build scripts require approval for: {packages}', { packages: pendingApproval.packages.join(', ') })),
      h('div', { className: 'bt-plg-banner-actions' },
        h('button', { type: 'button', className: 'bt-soft bt-soft-sm', disabled: busyId !== null, onClick: () => setPendingApproval(null) }, t('Cancel')),
        h('button', { type: 'button', className: 'bt-send bt-soft-sm', disabled: readOnly || busyId !== null, onClick: handleApproveBuilds }, t('Approve & install')))) : null,
  ].filter(Boolean)

  // Subview: Plugin detail
  const detailPlugin = subview?.plugin ? plugins.find(p => p.id === subview.plugin) : null
  if (detailPlugin) {
    return h('div', { className: 'bt-plugins-page' },
      banners,
      h(PluginDetailView, {
        key: detailPlugin.id,
        plugin: detailPlugin,
        busyId,
        readOnly,
        onBack: () => setSubview(null),
        onInstall: handleInstall,
        onToggle: handleToggle,
        onRemove: handleRemove,
        Section,
        Row,
      }))
  }

  // Subview: Add custom plugin & registries
  if (subview === 'add') {
    return h('div', { className: 'bt-plugins-page' },
      banners,
      h(AddCustomSection, {
        key: 'add-custom',
        view,
        busy: busyId !== null,
        readOnly,
        onBack: () => setSubview(null),
        onInstallDirect: body => runInstall(body, 'custom'),
        onMcpAdd: handleMcpAdd,
        Section,
        Row,
      }))
  }

  // Subview: Installed plugins summary
  if (subview === 'installed') {
    const installedOther = installedAll
    return h('div', { className: 'bt-plugins-page' },
      banners,
      h(Subview, { title: t('Installed'), onBack: () => setSubview(null) },
        installedOther.length > 0 ? h('section', { className: 'bt-plg-section' },
          h('div', { className: 'bt-plg-sec-head' }, h('h3', null, t('Installed plugins'))),
          h('div', { className: 'bt-plg-grid' },
            installedOther.map(plugin => h(PluginTile, {
              key: plugin.id,
              plugin,
              busyId,
              readOnly,
              onOpen: id => setSubview({ plugin: id }),
              onInstall: handleInstall,
              onToggle: handleToggle,
            })))) : null))
  }

  const searching = query.trim() !== ''
  const visibleDiscover = searching || category !== 'all' || showAllDiscover
    ? generalDiscover
    : generalDiscover.slice(0, PREVIEW_COUNT)
  const hasMoreDiscover = !searching && category === 'all' && !showAllDiscover && generalDiscover.length > PREVIEW_COUNT

  return h('div', { className: 'bt-plugins-page', 'aria-busy': loading || undefined },
    banners,
    h('div', { className: 'bt-plg-bar' },
      h('label', { className: 'bt-plg-search' },
        h(SearchIcon),
        h('input', {
          type: 'search',
          value: query,
          placeholder: t('Search plugins'),
          'aria-label': t('Search plugins'),
          onChange: e => setQuery(e.target.value),
        })),
      h('button', {
        type: 'button',
        className: 'bt-plg-pill',
        onClick: () => setSubview('add'),
      }, h(PlusIcon), t('Add plugin')),
      h(InstalledSummary, {
        plugins: activeInstalledIcons,
        count: installedAll.length,
        onClick: () => setSubview('installed'),
      }),
      h('button', {
        type: 'button',
        className: 'bt-plg-refresh',
        'aria-label': t('Refresh'),
        title: t('Refresh'),
        'data-spinning': refreshing ? '' : undefined,
        disabled: refreshing || loading || busyId !== null,
        onClick: () => void load(true),
      }, h(RefreshGlyph, { spinning: refreshing }))),
    h('div', { className: 'bt-plg-cats-row' },
      h('div', { className: 'bt-plg-cats', role: 'group', 'aria-label': t('Categories') },
        availableCategories.map(([id, label]) => h('button', {
          key: id,
          type: 'button',
          'aria-pressed': category === id,
          onClick: () => { setCategory(id); setShowAllDiscover(false) },
        }, t(label)))),
      openEnginePlugins ? h('button', {
        type: 'button',
        className: 'bt-plg-engine-link',
        onClick: openEnginePlugins,
      }, t('Engine plugins'), h(ChevronRightIcon)) : null),
    loading && !view
      ? h(DelayedLoading, null, h('p', { className: 'bt-plg-empty' }, t('Loading…')))
      : [
        generalInstalled.length > 0 ? h('section', { key: 'installed-general', className: 'bt-plg-section' },
          h('div', { className: 'bt-plg-sec-head' },
            h('h3', null, t('Installed plugins'))),
          h('div', { className: 'bt-plg-grid' },
            generalInstalled.map(plugin => h(PluginTile, {
              key: plugin.id,
              plugin,
              busyId,
              readOnly,
              onOpen: id => setSubview({ plugin: id }),
              onInstall: handleInstall,
              onToggle: handleToggle,
            })))) : null,
        visibleDiscover.length > 0 ? h('section', { key: 'discover', className: 'bt-plg-section' },
          h('div', { className: 'bt-plg-sec-head' },
            h('h3', null, t('Discover')),
            hasMoreDiscover ? h('button', { type: 'button', className: 'bt-plg-all', onClick: () => setShowAllDiscover(true) }, t('See all')) : null),
          h('div', { className: 'bt-plg-grid' },
            visibleDiscover.map(plugin => h(PluginTile, {
              key: plugin.id,
              plugin,
              busyId,
              readOnly,
              onOpen: id => setSubview({ plugin: id }),
              onInstall: handleInstall,
              onToggle: handleToggle,
            })))) : null,
        !searching && category === 'all' && generalInstalled.length === 0 && visibleDiscover.length === 0
          ? h('section', { key: 'extensions-invite', className: 'bt-plg-section' },
            h('div', { className: 'bt-plg-sec-head' },
              h('h3', null, t('Other plugins'))),
            h('div', { className: 'bt-plg-ext-card' },
              h('span', { className: 'bt-plg-ext-mark', 'aria-hidden': true }, h(ExtensionsClusterMark)),
              h('div', { className: 'bt-plg-ext-copy' },
                h('span', { className: 'bt-plg-ext-title' }, t('Extend Bots with more capabilities')),
                h('span', { className: 'bt-plg-ext-sub' }, t('Add DSH packages, MCP servers, or third-party plugin registries'))),
              h('button', {
                type: 'button',
                className: 'bt-plg-btn',
                onClick: () => setSubview('add'),
              }, h(PlusIcon), t('Add plugin'))))
          : null,
        generalInstalled.length === 0 && visibleDiscover.length === 0
          ? h('p', { key: 'empty', className: 'bt-plg-empty' }, t('No matching plugins'))
          : null,
      ],
    engineDiagnostics)
}
