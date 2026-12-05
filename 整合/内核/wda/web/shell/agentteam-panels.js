// Loaded by the DS Bot desktop UI's same-origin plugin manifest.
export function apply(ctx) {
  const { createElement } = ctx.get('react')
  const panels = [
    { view: 'mcp', label: 'MCP 连接器', icon: 'M', section: 'servers' },
    { view: 'media', label: '图片与视频', icon: '图' },
    { view: 'library', label: '知识库', icon: '知' },
    { view: 'plugins', label: '插件', icon: '插' },
    { view: 'settings', label: '内核设置', icon: '设' },
  ]
  for (const { view, label, icon, section } of panels) {
    const key = 'agentteam-' + view
    const query = new URLSearchParams({ view, embedded: '1' })
    if (section) query.set('section', section)
    ctx.slot({ name: 'sidebar.panellist', id: key, label }, () => icon)
    ctx.slot({ name: 'main', key }, () => createElement('iframe', {
      title: label,
      src: '/console?' + query,
      style: { width: '100%', height: 'calc(100% - 3rem)', border: 0 },
    }))
  }
}
