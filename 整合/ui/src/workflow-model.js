export const NODE_TYPES = {
  agent: { label: '员工执行', icon: '✦', color: 'violet', description: '交给指定员工执行' },
  review: { label: '人工确认', icon: '✓', color: 'amber', description: '确认交付，再继续下一步' },
  mail: { label: '邮件草稿', icon: '↗', color: 'blue', description: '将上游结果保存为邮件草稿' },
  handoff: { label: '交接', icon: '⇄', color: 'green', description: '由协作者提交交付内容' },
}

export const STATUS = {
  pending: '未开始', running: '运行中', waiting: '待人工处理', paused: '已暂停',
  done: '已完成', completed: '已完成', failed: '失败', rejected: '未通过',
  cancelled: '已停止', interrupted: '已中断',
}

export function newNode(kind, index = 0) {
  return {
    id: `step-${crypto.randomUUID().slice(0, 8)}`, kind, name: NODE_TYPES[kind].label,
    assignee: '', instruction: '', acceptance: '', recipient: '', depends: [],
    position: { x: 50 + (index % 3) * 320, y: 60 + Math.floor(index / 3) * 210 },
  }
}

export const TEMPLATES = [
  { id: 'content', name: '出海内容生产', caption: '审核 → 本土化 → 改编 → 成片 → 确认 → 发布 → 复盘', icon: '✦', count: 8 },
  { id: 'research', name: '市场研究与决策', caption: '多角度研究，汇总形成建议', icon: '◎', count: 4 },
  { id: 'review', name: '团队交付与审核', caption: '人工交接与审批，可直接试跑', icon: '✓', count: 3 },
]

export function template(id = 'content', roomId = '') {
  const definitions = {
    content: [
      ['agent', '源稿审核', '审核中文原稿并逐条指回原句。源稿红灯时停止整篇，不做市场扩展与生成。', [], 40, 200],
      ['agent', '九市场本土化', '源稿通过后按市场分别改写，输出原句、改后、改变内容；本土化失败不进入当地审核。', [0], 360, 200],
      ['agent', '当地文本审核', '逐市场审核；红灯只冻结对应市场。未审核通过的内容不能生成或发布。', [1], 680, 200],
      ['agent', '图文与视频改编', '为通过审核的市场准备图文卡片与短视频分镜；空分镜与X正文超限停在改编。', [2], 1000, 200],
      ['agent', '方舟成片制作', '按审核通过的卡片与分镜生成媒体，记录任务号与成片版本。失败或超时不能进入待确认。', [3], 1320, 200],
      ['review', '逐市场与容器确认', '核对一个市场×一种容器×当前成片版本。改稿重生成后需重新确认。此步骤不替代发布接口的安全闸门。', [4], 1640, 200],
      ['agent', '平台运营', '整理对应平台发布稿，经安全闸门人工确认后才发布；只重试失败平台，不重复发布成功项。', [5], 1960, 200],
      ['agent', '增长复盘', '只读取已发布内容到期的24/72小时数据，无涨粉数据不作沿用判断。下一篇只形成草稿，不自动发布。', [6], 2280, 200],
    ],
    research: [
      ['agent', '竞品研究', '研究竞品定位、价格与渠道，保留资料来源。', [], 50, 70],
      ['agent', '用户需求研究', '研究用户需求和评价，区分事实与推断。', [], 50, 330],
      ['agent', '形成市场建议', '交叉验证两份研究，输出机会、风险与行动建议。', [0, 1], 380, 200],
      ['review', '决策审核', '审核证据与建议，给出明确决策和下一步。', [2], 710, 200],
    ],
    review: [
      ['handoff', '提交任务材料', '填写任务背景、资料链接和交付内容。', [], 50, 200],
      ['review', '负责人审核', '核对材料和交付内容，填写审核意见。', [0], 380, 200],
      ['handoff', '确认交付', '确认接收，填写交付地址或验收说明。', [1], 710, 200],
    ],
  }
  const chosen = TEMPLATES.find(item => item.id === id) || TEMPLATES[0]
  const rows = definitions[chosen.id]
  const nodes = rows.map(([kind, name, instruction, , x, y], index) => ({
    ...newNode(kind, index), name, instruction, position: { x, y },
    assignee: chosen.id === 'content' ? ['skill_specialist', 'document_specialist', 'skill_specialist', 'code_engineer', 'desktop_operator', '', 'quick_commands', 'spreadsheet_specialist'][index] : '',
    acceptance: kind === 'review' ? '审核人明确确认通过，并记录意见。' : '交付内容完整，可追溯、可复用。',
  }))
  rows.forEach((row, index) => { nodes[index].depends = row[3].map(dependency => nodes[dependency].id) })
  return { name: chosen.name, description: chosen.caption, room_id: roomId, nodes }
}

export function graphError(nodes) {
  const ids = new Set(nodes.map(node => node.id))
  if (nodes.some(node => node.depends.some(id => !ids.has(id) || id === node.id))) return '依赖节点无效'
  const visited = new Set()
  while (visited.size < ids.size) {
    const next = nodes.filter(node => !visited.has(node.id) && node.depends.every(id => visited.has(id)))
    if (!next.length) return '不能形成循环依赖，请调整连线'
    next.forEach(node => visited.add(node.id))
  }
  return ''
}

export function layout(nodes) {
  const levels = new Map()
  for (let pass = 0; pass < nodes.length; pass += 1) {
    nodes.forEach(node => {
      if (node.depends.every(id => levels.has(id))) levels.set(node.id, Math.max(-1, ...node.depends.map(id => levels.get(id))) + 1)
    })
  }
  const counts = new Map()
  return nodes.map(node => {
    const level = levels.get(node.id) || 0
    const row = counts.get(level) || 0
    counts.set(level, row + 1)
    return { ...node, position: { x: 50 + level * 320, y: 80 + row * 220 } }
  })
}
