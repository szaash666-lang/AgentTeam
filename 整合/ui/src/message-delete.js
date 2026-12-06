import { createElement as h, useState } from 'react'
import { call } from '../client/api.js'
import { TrashIcon } from '../client/icons.js'

export function DeletableMessage({ sessionId, seq, roomId, messageId, children, disabled = false }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [removed, setRemoved] = useState(false)
  const remove = async () => {
    if (busy || !window.confirm('删除这条消息？删除后不能恢复。')) return
    setBusy(true)
    setError('')
    try {
      await call('message-delete', roomId ? { roomId, messageId } : { sessionId, seq })
      setRemoved(true)
    } catch (failure) { setError(failure.message) }
    finally { setBusy(false) }
  }
  if (removed) return null
  return h('div', { className: 'at-message-row' }, children,
    !disabled && (messageId || Number.isInteger(seq)) ? h('button', { type: 'button', className: 'bt-tool at-message-delete', title: '删除这条消息', 'aria-label': '删除这条消息', disabled: busy, onClick: remove }, h(TrashIcon)) : null,
    error ? h('div', { className: 'at-message-error', role: 'alert' }, error) : null)
}
