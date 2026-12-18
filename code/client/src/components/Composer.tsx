interface Props {
  draft: string
  status: string
  pending: boolean
  returnVisible: boolean
  onDraft: (text: string) => void
  onSubmit: () => void
  onReturn: () => void
  onLeaveHand?: () => void
}

export function Composer({ draft, status, pending, returnVisible, onDraft, onSubmit, onReturn, onLeaveHand }: Props) {
  const canSend = Boolean(draft.trim()) && !pending
  return (
    <div className="composer">
      {returnVisible && <button className="control primary table-return" type="button" onClick={onReturn}>К столу</button>}
      <div className="frontend-composer-row">
        <form className="input-pill" onSubmit={event => { event.preventDefault(); if (canSend) onSubmit() }}>
          <textarea name="text" rows={1} required value={draft} onChange={event => onDraft(event.target.value)}
            onKeyDown={event => {
              if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return
              event.preventDefault()
              if (canSend && !event.repeat) event.currentTarget.form?.requestSubmit()
            }}
            placeholder="Задай вопрос по теории или опиши раздачу" aria-label="Сообщение" />
          <button type="submit" disabled={!canSend}>Отправить</button>
        </form>
        <button className="control leave-hand" type="button" onClick={onLeaveHand} disabled={!onLeaveHand} aria-label="Покинуть раздачу">
          <span className="leave-hand-label">Покинуть раздачу</span>
          <span className="leave-hand-short" aria-hidden="true">Выйти</span>
        </button>
      </div>
      <p className="disclaimer" role="status">{status || 'Ответы генерирует ИИ, и они могут содержать ошибки'}</p>
    </div>
  )
}
