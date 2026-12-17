import type { Ref } from 'react'
import { formatBB, type Hand } from '../modules/chatTypes'
import { PlayingCard, PokerTable } from './PokerTable'

interface Props {
  hand: Hand
  sectionRef: Ref<HTMLElement>
  onStep: (step: number) => void
  onGoToHand: () => void
}

export function HandTable({ hand, sectionRef, onStep, onGoToHand }: Props) {
  const { stepIndex, steps } = hand
  const step = steps[stepIndex]
  const playerSteps = steps
    .map((step, index) => ({ ...step, index }))
    .filter(({ label, quality, index }) => label && quality !== 'opponent' && !(hand.setup && index === 0))
  if (!step) return null
  return (
    <section className="hand-view" id="review-table" ref={sectionRef} tabIndex={-1} aria-label="Стол">
      <div className={`step-state${playerSteps.length ? '' : ' empty-steps'}`}>
        <div className="step-dots" role="group" aria-label="Действия игрока">
          {playerSteps.map(({ label, quality, index }) => (
            <button
              key={index}
              type="button"
              className={`step-dot ${quality ?? ''}${index === stepIndex ? ' current' : ''}`}
              title={label}
              aria-label={`Ход ${index + 1}. ${label}`}
              aria-pressed={index === stepIndex}
              onClick={() => onStep(index)}
            />
          ))}
        </div>
      </div>
      <PokerTable
        board={step.board}
        pot={<div className="pot">
          {step.pot === null ? 'Банк не указан' : `Банк ${formatBB(step.pot)}`}
          {step.bigBlindInInitialBb !== undefined && ` · Блайнд ${step.bigBlindInInitialBb.toLocaleString('ru-RU')} нач. ББ`}
        </div>}
        cards={hand.holdingClass ? <span>{hand.holdingClass}</span> : hand.cards.map((card, index) => card ? <PlayingCard key={index} card={card} /> : <span key={index} className="slot" aria-hidden="true" />)}
        hero={<div><b>{hand.heroPosition ? `Вы · ${hand.heroPosition}` : 'Вы'}</b><span>{step.hero}</span></div>}
        opponent={<div><b>{hand.opponentPosition ? `Соперник · ${hand.opponentPosition}` : 'Соперник'}</b><span>{[step.opponent, step.opponentAction].filter(Boolean).join(' · ')}</span></div>}
        dealerPosition={hand.heroPosition === 'BTN' ? 'hero' : hand.opponentPosition === 'BTN' ? 'opponent' : undefined}
      />
      <div className="hand-controls">
        <div className="step-nav">
          <button className="control" type="button" disabled={stepIndex === 0} onClick={() => onStep(stepIndex - 1)}>← Назад</button>
          <button className="control" type="button" disabled={stepIndex === steps.length - 1} onClick={() => onStep(stepIndex + 1)}>Вперёд →</button>
        </div>
        <button className="control message-link" type="button" onClick={onGoToHand}>К раздаче {Boolean(hand.unread) && <span className="unread">{hand.unread}</span>}</button>
      </div>
    </section>
  )
}
