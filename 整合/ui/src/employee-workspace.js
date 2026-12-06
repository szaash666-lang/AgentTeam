import { createElement as h, useEffect, useState } from 'react'
import { call } from '../client/api.js'
import './employee-workspace.css'
import { OverseasTask } from './overseas-task.js'

export function EmployeeWorkspace({ bot, sessionId, actions }) {
  const [selected, setSelected] = useState(null)
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [source, setSource] = useState('')
  const [market, setMarket] = useState('en')
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')
  const refresh = async () => setData(await call('overseas-workspace', { employeeId: bot.id }))
  const createDraft = async () => {
    if (busy || !source.trim()) return
    setBusy(true); setError(''); setNotice('正在审核和准备草稿…')
    try {
      const result = await call('overseas-prepare', { source: source.trim(), markets: market === 'all' ? undefined : [market], sessionId })
      setNotice(`${result.id} · ${result.state}${result.error ? ' · ' + result.error : ''}`)
      await refresh()
    } catch (failure) { setError(failure.message); setNotice('') }
    finally { setBusy(false) }
  }
  const run = async (action, piece, cut) => {
    if (busy) return
    if (action === 'render' && !window.confirm('调用已配置的方舟服务制作成片，可能产生生成费用。继续？')) return
    const instruction = action === 'revise' ? window.prompt('填写修改要求。旧版本的发布确认将作废。') : undefined
    if (action === 'revise' && !instruction?.trim()) return
    setBusy(true); setError(''); setNotice('正在处理…')
    try {
      const result = await call('overseas-action', { action, piece_id: piece.id, market: cut?.market, container: cut?.container, instruction, sessionId })
      setNotice(result.error || result.prompt || result.state || '数据已更新')
      await refresh()
    } catch (failure) { setError(failure.message); setNotice('') }
    finally { setBusy(false) }
  }
  useEffect(() => { setSelected(null); setData(null); setSource(''); setError('') }, [bot?.id])
  useEffect(() => {
    if (!selected || busy || !['chief', 'desktop_operator'].includes(bot?.id)) return
    const piece = data?.tasks?.find(task => Object.values(task.cuts || {}).some(cut => cut.state === '生成中'))
    const cut = piece && Object.values(piece.cuts).find(item => item.state === '生成中')
    if (!cut) return
    let alive = true
    const timer = setTimeout(async () => {
      try {
        await call('overseas-action', { action: 'media_status', piece_id: piece.id, market: cut.market, container: cut.container, sessionId })
        const updated = await call('overseas-workspace', { employeeId: bot.id })
        if (alive) setData(updated)
      } catch (failure) { if (alive) setError(failure.message) }
    }, 5000)
    return () => { alive = false; clearTimeout(timer) }
  }, [selected, busy, bot?.id, data, sessionId])
  useEffect(() => {
    if (!selected) return
    let alive = true
    setError('')
    call('overseas-workspace', { employeeId: bot.id }).then(result => { if (alive) setData(result) }).catch(failure => { if (alive) setError(failure.message) })
    return () => { alive = false }
  }, [bot?.id, selected])
  if (!bot?.entries?.length) return null
  const prepare = () => {
    const reader = data?.readers?.find(item => item.market === market)
    const text = `请执行【${selected}】。目标市场：${reader?.language || market}。\n${source.trim()}\n按本岗位交付要求处理；未通过审核不得生成，未获当前成片版本的人工确认不得发布。`
    window.dispatchEvent(new CustomEvent('agentteam:prepare', { detail: { sessionId, text } }))
    setSelected(null)
  }
  return h('section', { className: 'at-employee-workspace', 'data-project-employee': '' },
    h('div', { className: 'at-employee-entries' }, bot.entries.map(entry => h('button', { key: entry, className: 'bt-soft bt-soft-sm', 'aria-expanded': selected === entry, onClick: () => setSelected(selected === entry ? null : entry) }, entry)),
      h('button', { className: 'bt-tool', title: '项目引导', 'aria-label': '项目引导', onClick: () => window.dispatchEvent(new Event('agentteam:guide')) }, '?')),
    selected ? h('div', { className: 'at-employee-panel' },
      h('div', { className: 'at-employee-panel-head' }, h('strong', null, selected), h('button', { className: 'bt-soft bt-soft-sm', onClick: () => setSelected(null) }, '收起')),
      error ? h('p', { role: 'alert' }, error) : null,
      notice ? h('p', { role: 'status' }, notice) : null,
      h('label', null, '市场 ', h('select', { value: market, disabled: busy, onChange: event => setMarket(event.target.value) }, bot.id === 'chief' ? h('option', { value: 'all' }, '全部九个市场') : null, (data?.readers || [{ market: 'en', language: '英语' }]).map(item => h('option', { key: item.market, value: item.market }, item.language)))),
      selected === '市场与读者卡' ? h('dl', { className: 'at-reader' }, Object.entries(data?.readers?.find(item => item.market === market) || {}).filter(([key]) => ['region', 'reader', 'units', 'currency', 'date_format', 'disclosure', 'layout'].includes(key)).map(([key, value]) => h('div', { key }, h('dt', null, ({ region: '地区', reader: '读者', units: '单位', currency: '货币', date_format: '日期', disclosure: '披露', layout: '排版' })[key]), h('dd', null, String(value))))) : null,
      h('textarea', { 'aria-label': '岗位任务内容', rows: 3, value: source, onChange: event => setSource(event.target.value), placeholder: '粘贴原稿、任务编号或需要处理的内容' }),
      h('div', { className: 'at-employee-entries' }, h('button', { className: 'bt-send', disabled: busy || !source.trim(), onClick: prepare }, '带入对话'), bot.id === 'chief' ? h('button', { className: 'bt-send', disabled: busy || !source.trim(), onClick: createDraft }, '准备出海草稿') : null, h('button', { className: 'bt-soft', onClick: () => actions.openSettings('models') }, '模型与服务'), h('button', { className: 'bt-soft', disabled: busy, onClick: () => refresh().catch(failure => setError(failure.message)) }, '刷新任务')),
      h('details', { open: true }, h('summary', null, `已有出海任务 · ${data?.tasks?.length || 0}`), (data?.tasks || []).map(piece => h(OverseasTask, { key: piece.id, piece, botId: bot.id, busy, run })))) : null)
}
