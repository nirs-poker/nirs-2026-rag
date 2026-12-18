import { Fragment } from 'react'
import { cardLabel, formatBB, type Chat, type Hand, type Message } from '../modules/chatTypes'
import { HoleCards } from './PokerTable'

function MessageList({ messages, onRetry }: { messages: Message[]; onRetry?: (message: Message) => void }) {
  return messages.map(message => (
    <div className={`msg ${message.role}`} key={message.id} id={`message-${message.id}`}>
      <div className="bubble">
        {message.heading && <div className="rec-action">{message.heading}</div>}
        <p>{message.text}</p>
        {message.role === 'user' && ['error', 'pending'].includes(message.status ?? '') && onRetry && <button onClick={() => onRetry(message)}>{message.status === 'error' ? 'Повторить запрос' : 'Проверить ответ'}</button>}
        {message.sources && message.sources.length > 0 && (
          <details className="message-sources">
            <summary>Источники · {message.sources.length}</summary>
            <ul>
              {message.sources.map(source => (
                <li key={source.id}>
                  <strong>{source.id} · {source.title}</strong>
                  <p>{source.text}</p>
                </li>
              ))}
            </ul>
          </details>
        )}
      </div>
    </div>
  ))
}

const streetNames = { '': 'Улица не указана', preflop: 'Префлоп', flop: 'Флоп', turn: 'Тёрн', river: 'Ривер' }

function ResponseLoading() {
  return (
    <div className="msg bot response-loading" role="status" aria-label="Ожидание ответа">
      <div className="bubble shuffle-bubble">
        <div className="shuffle-deck" aria-hidden="true">
          <span className="shuffle-card" /><span className="shuffle-card" /><span className="shuffle-card" />
        </div>
      </div>
    </div>
  )
}

function HandThread({ hand, selected, pending, onSelect, onToggle, onRetry }: {
  hand: Hand
  selected: boolean
  pending: boolean
  onSelect: () => void
  onToggle: (open: boolean) => void
  onRetry?: (message: Message) => void
}) {
  const latest = hand.steps.at(-1)
  const boardLength = latest?.board.length ?? 0
  const street = hand.street !== undefined ? streetNames[hand.street]
    : boardLength === 5 ? 'Ривер' : boardLength === 4 ? 'Тёрн' : boardLength === 3 ? 'Флоп' : 'Префлоп'
  const cardsLabel = hand.holdingClass ?? hand.cards.map((card, index) => {
    if (card) return cardLabel(card)
    const rank = hand.cardRanks?.[index]
    return rank ? `${rank === 'T' ? '10' : rank} без масти` : 'Карта не указана'
  }).join(' ')
  return (
    <details
      className="hand-thread"
      id={hand.id}
      data-selected={selected || undefined}
      open={hand.open}
      onToggle={event => onToggle(event.currentTarget.open)}
    >
      <summary className="hand-summary">
        <span className="hand-cards" role="img" aria-label={cardsLabel}>
          <HoleCards cards={hand.cards} cardRanks={hand.cardRanks} holdingClass={hand.holdingClass} />
        </span>
        <span className="hand-summary-info">
          {hand.heroPosition && hand.opponentPosition ? `${hand.heroPosition} против ${hand.opponentPosition}` : 'Раздача'}
          <small>{street}{latest && latest.pot !== null ? ` · ${formatBB(latest.pot)}` : ''}</small>
        </span>
      </summary>
      <div className="hand-messages">
        <button className="control primary hand-selection" type="button" onClick={onSelect} disabled={selected}>Выбрать</button>
        {hand.setup?.actions && <p className="hand-context">{hand.setup.actions}</p>}
        {hand.setup && hand.setup.ante > 0 && <p className="hand-context">Анте {formatBB(hand.setup.ante)}</p>}
        <MessageList messages={hand.messages} onRetry={onRetry} />
        {pending && <ResponseLoading />}
      </div>
    </details>
  )
}

export function ChatFeed({ chat, pendingHandId, onSelect, onToggle, onRetry }: {
  onRetry?: (message: Message, handId: string | null) => void
  chat: Chat
  pendingHandId?: string | null
  onSelect: (id: string) => void
  onToggle: (id: string, open: boolean) => void
}) {
  const hands = new Set(chat.hands.map(hand => hand.id))
  const messagesByHand = new Map<string | undefined, Message[]>()
  for (const message of chat.messages) {
    const handId = message.afterHandId && hands.has(message.afterHandId) ? message.afterHandId : undefined
    const messages = messagesByHand.get(handId)
    if (messages) messages.push(message)
    else messagesByHand.set(handId, [message])
  }
  return (
    <div className="chat" aria-label="Сообщения чата">
      <div className="inner">
        <MessageList messages={messagesByHand.get(undefined) ?? []} onRetry={onRetry && (message => onRetry(message, null))} />
        {chat.hands.map(hand => (
          <Fragment key={hand.id}>
            <HandThread
              hand={hand}
              selected={chat.selectedHandId === hand.id}
              pending={pendingHandId === hand.id}
              onSelect={() => onSelect(hand.id)}
              onToggle={open => onToggle(hand.id, open)}
              onRetry={onRetry && (message => onRetry(message, hand.id))}
            />
            <MessageList messages={messagesByHand.get(hand.id) ?? []} onRetry={onRetry && (message => onRetry(message, null))} />
          </Fragment>
        ))}
        {pendingHandId === null && <ResponseLoading />}
      </div>
    </div>
  )
}
