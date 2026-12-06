import { createElement as h } from 'react'

export function OverseasTask({ piece, botId, busy, run }) {
  const visual = botId === 'chief' || botId === 'desktop_operator'
  const operator = botId === 'chief' || botId === 'quick_commands'
  return h('details', { className: 'at-piece' },
    h('summary', null, `${piece.id} · ${piece.state}`),
    h('p', null, piece.source),
    piece.error ? h('p', { role: 'alert' }, piece.error) : null,
    ...(piece.hits || []).map((hit, index) => h('p', { key: `hit-${index}` }, `${hit.level} · ${hit.sentence}：${hit.reason}`)),
    ...Object.values(piece.cuts || {}).map(cut => h('details', { key: `${cut.market}-${cut.container}`, className: 'at-cut' },
      h('summary', null, `${cut.card?.language || cut.market} · ${cut.container === 'image' ? '图文' : '短视频'} · ${cut.state}`),
      cut.error ? h('p', { role: 'alert' }, cut.error) : null,
      h('div', { className: 'at-employee-entries' },
        ['chief', 'code_engineer'].includes(botId) && ['待生成', '改编', '待确认', '成片失败'].includes(cut.state) ? h('button', { className: 'bt-soft bt-soft-sm', disabled: busy, onClick: () => run('revise', piece, cut) }, '重新改编') : null,
        visual && ['待生成', '成片失败'].includes(cut.state) ? h('button', { className: 'bt-soft bt-soft-sm', disabled: busy, onClick: () => run('render', piece, cut) }, cut.state === '待生成' ? '制作成片' : '继续原任务') : null,
        visual && ['生成中', '成片失败'].includes(cut.state) ? h('button', { className: 'bt-soft bt-soft-sm', disabled: busy, onClick: () => run('media_status', piece, cut) }, '查询成片') : null,
        operator && cut.state === '待确认' ? h('button', { className: 'bt-soft bt-soft-sm', disabled: busy, onClick: () => run('request_confirmation', piece, cut) }, '申请发布确认') : null,
        operator && cut.deliveries?.some(delivery => delivery.status === '失败') ? h('button', { className: 'bt-soft bt-soft-sm', disabled: busy, onClick: () => run('retry_failed', piece, cut) }, '重试失败平台') : null),
      h('div', { className: 'at-localization' }, h('div', { className: 'at-localization-head' }, h('strong', null, '原句'), h('strong', null, '当地表达'), h('strong', null, '调整')), ...(cut.localization_rows || []).map((row, index) => h('div', { key: index }, h('p', null, row.original), h('p', { dir: cut.card?.layout || 'ltr' }, row.rewritten), h('p', null, row.changed.join('、'))))),
      cut.container === 'image' ? (cut.cards || []).map((card, index) => h('div', { key: index }, h('strong', null, card.point), h('p', { dir: card.rtl ? 'rtl' : 'ltr' }, card.on_image), h('p', null, card.prompt), h('p', null, card.alt))) : h('div', null,
        h('p', { dir: cut.card?.layout || 'ltr' }, cut.story?.script),
        ...(cut.story?.shots || []).map((shot, index) => h('p', { key: index }, `${index + 1} · ${shot.duration}s · ${shot.prompt} · ${shot.line}`))),
      ...(cut.deliveries || []).map(delivery => h('p', { key: delivery.platform }, `${delivery.platform} · ${delivery.status}${delivery.error ? ' · ' + delivery.error : ''}`)))),
    ['chief', 'spreadsheet_specialist'].includes(botId) ? h('button', { className: 'bt-soft bt-soft-sm', disabled: busy, onClick: () => run('collect', piece) }, '回收数据') : null,
    piece.brief ? h('p', null, piece.brief) : null)
}
