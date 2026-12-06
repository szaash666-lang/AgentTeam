import { createElement as h, useEffect, useLayoutEffect, useRef, useState } from 'react'
import './project-tour.css'

const STEPS = [
  { target: '.bt-side-top,.bt-rail-top,.dsb-side', title: '欢迎来到内容出海团队', cue: '七位员工分工协作：审核、本土化、改编、制作、发布、复盘。左上角加号可以新建群聊。' },
  { target: '[data-project-employee]', title: '每位员工都有自己的工作入口', cue: '切换员工后，这里显示对应岗位功能。点选功能可查看任务并准备对话草稿。' },
  { target: '[data-bt-composer]', title: '从一篇原稿开始', cue: '输入原稿和目标市场，或添加文件。发送后员工使用配置的对话模型处理；未配置时先连接模型。' },
  { target: '.gc-tabs,.bt-side-top,.bt-rail-top', title: '群聊协作', cue: '通过加号新建群聊。群内的聊天、分工、结果分别用于讨论、安排步骤和查看交付；分工中的邮箱与连接用于邮件协作。' },
  { target: '.at-employee-entries', title: '发布前必须由你确认', cue: '审核红灯不能放行。确认绑定一个市场、一种容器和当前成片版本；重做后需要重新确认。' },
  { target: '[data-bt-composer]', title: '继续配置你的客户端', cue: '接下来在实际设置中连接模型、管理员工、创建群聊和调整强调色。你随时可以取消引导。' },
]

export function ProjectTour({ ready, actions }) {
  const [open, setOpen] = useState(true)
  const [index, setIndex] = useState(0)
  const [spot, setSpot] = useState(null)
  const card = useRef(null)
  const step = STEPS[index]
  const dismiss = () => setOpen(false)
  useEffect(() => {
    const restart = () => { setIndex(0); setOpen(true) }
    window.addEventListener('agentteam:guide', restart)
    return () => window.removeEventListener('agentteam:guide', restart)
  }, [])
  useLayoutEffect(() => {
    if (!open || !ready) return
    const measure = () => {
      const target = [...document.querySelectorAll(step.target)].find(node => { const box = node.getBoundingClientRect(); return box.width > 0 && box.height > 0 && box.bottom > 0 && box.top < innerHeight })
      const box = target?.getBoundingClientRect()
      setSpot(box ? { left: Math.max(8, box.left - 5), top: Math.max(8, box.top - 5), width: Math.min(box.width + 10, innerWidth - 16), height: Math.min(box.height + 10, innerHeight - 16) } : null)
    }
    measure()
    card.current?.focus()
    const observer = new ResizeObserver(measure)
    observer.observe(document.body)
    window.addEventListener('resize', measure)
    window.addEventListener('scroll', measure, true)
    const timer = setTimeout(measure, 600)
    return () => { observer.disconnect(); clearTimeout(timer); window.removeEventListener('resize', measure); window.removeEventListener('scroll', measure, true) }
  }, [open, ready, index])
  useEffect(() => {
    if (!open || !ready) return
    const keydown = event => {
      if (event.key === 'Escape') { event.preventDefault(); event.stopImmediatePropagation(); setOpen(false) }
      if (event.key === 'Tab') {
        const buttons = [...card.current.querySelectorAll('button:not(:disabled)')]
        const current = buttons.indexOf(document.activeElement)
        const next = event.shiftKey ? (current <= 0 ? buttons.length - 1 : current - 1) : (current + 1) % buttons.length
        event.preventDefault(); buttons[next]?.focus()
      }
    }
    window.addEventListener('keydown', keydown, true)
    return () => window.removeEventListener('keydown', keydown, true)
  }, [open, ready])
  if (!open || !ready) return null
  const width = Math.min(340, innerWidth - 32)
  const left = spot ? Math.min(innerWidth - width - 16, Math.max(16, spot.left + spot.width + 20)) : Math.max(16, (innerWidth - width) / 2)
  const top = spot ? Math.max(16, Math.min(innerHeight - 270, spot.top + 20)) : Math.max(16, (innerHeight - 260) / 2)
  return h('div', { className: 'bt-tour-layer at-project-tour', role: 'dialog', 'aria-modal': true, 'aria-label': '项目引导' },
    h('div', { className: spot ? 'bt-tour-backdrop' : 'bt-tour-backdrop bt-tour-backdrop-dim' }),
    spot ? h('div', { className: 'bt-tour-spot', style: spot }) : null,
    h('div', { className: 'bt-tour-card', ref: card, tabIndex: -1, style: { width, left, top } },
      h('div', { className: 'bt-tour-head' }, h('strong', { className: 'bt-tour-title' }, step.title), h('span', { className: 'bt-tour-count' }, `${index + 1} / ${STEPS.length}`)),
      h('p', { className: 'bt-tour-cue' }, step.cue),
      h('div', { className: 'bt-tour-foot' }, h('button', { className: 'bt-tour-skip', onClick: dismiss }, '取消引导'),
        h('div', { className: 'bt-tour-nav' }, index ? h('button', { className: 'bt-soft', onClick: () => setIndex(index - 1) }, '上一步') : null,
          h('button', { className: 'bt-send', onClick: () => { if (index < STEPS.length - 1) setIndex(index + 1); else { setOpen(false); actions.openSettings('guide') } } }, index === STEPS.length - 1 ? '进入设置引导' : '下一步')))))
}
