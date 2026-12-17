import { useEffect, useId, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { ranks, suits, type Card, type Rank, type Suit } from '../modules/chatTypes'
import { PlayingCard } from './PokerTable'

export interface CardDraft {
  rank: Rank | ''
  suit: Suit | ''
}

interface Props {
  name: string
  label: string
  card: CardDraft
  otherCards: CardDraft[]
  disabled?: boolean
  onChange: (card: CardDraft) => void
}

const suitNames = { s: 'пики', h: 'червы', d: 'бубны', c: 'трефы' } satisfies Record<Suit, string>
const menuWidth = 238

function menuPosition(trigger: HTMLElement) {
  const { left, top, bottom } = trigger.getBoundingClientRect()
  const above = top - 14
  const below = window.innerHeight - bottom - 14
  const opensUp = below < 360 && above > below
  return {
    left: Math.max(8, Math.min(left, window.innerWidth - menuWidth - 8)),
    top: opensUp ? undefined : bottom + 6,
    bottom: opensUp ? window.innerHeight - top + 6 : undefined,
    maxHeight: Math.min(524, Math.max(above, below)),
    width: menuWidth,
  }
}

export function CardPicker({ name, label, card, otherCards, disabled, onChange }: Props) {
  const id = useId()
  const trigger = useRef<HTMLButtonElement>(null)
  const popup = useRef<HTMLDivElement>(null)
  const timer = useRef<number | undefined>(undefined)
  const [placement, setPlacement] = useState<ReturnType<typeof menuPosition> | null>(null)
  const [side, setSide] = useState<{ rank: Rank; offset: number; focus: boolean } | null>(null)
  const open = placement !== null && !disabled

  useEffect(() => {
    if (!open) return
    popup.current?.querySelector<HTMLElement>('[data-first]')?.focus()

    function dismiss(event: Event) {
      if (event.target instanceof Node && !popup.current?.contains(event.target) &&
          !trigger.current?.contains(event.target)) setPlacement(null)
    }

    function escape(event: KeyboardEvent) {
      if (event.key !== 'Escape') return
      event.preventDefault()
      setPlacement(null)
      trigger.current?.focus({ preventScroll: true })
    }

    function resize() {
      if (trigger.current) setPlacement(menuPosition(trigger.current))
      setSide(null)
    }

    document.addEventListener('pointerdown', dismiss)
    document.addEventListener('focusin', dismiss)
    document.addEventListener('scroll', dismiss, true)
    document.addEventListener('keydown', escape)
    window.addEventListener('resize', resize)
    return () => {
      window.clearTimeout(timer.current)
      document.removeEventListener('pointerdown', dismiss)
      document.removeEventListener('focusin', dismiss)
      document.removeEventListener('scroll', dismiss, true)
      document.removeEventListener('keydown', escape)
      window.removeEventListener('resize', resize)
    }
  }, [open])

  useEffect(() => {
    if (side?.focus) popup.current?.querySelector<HTMLElement>('.card-menu-suits button:not(:disabled)')?.focus()
  }, [side])

  function choose(next: CardDraft) {
    onChange(next)
    setPlacement(null)
    trigger.current?.focus({ preventScroll: true })
  }

  function reveal(rank: Rank, row: HTMLElement, focus = false) {
    window.clearTimeout(timer.current)
    const menuTop = popup.current?.getBoundingClientRect().top ?? 0
    const rowTop = row.getBoundingClientRect().top
    setSide({ rank, offset: Math.max(0, Math.min(rowTop - menuTop, window.innerHeight - menuTop - 140)), focus })
  }

  const suitCodes = Object.keys(suits) as Suit[]
  const firstRank = card.rank || ranks.find(rank => otherCards.filter(other => other.rank === rank).length < 4)

  return (
    <>
      <input type="hidden" name={`${name}_rank`} value={card.rank} disabled={disabled} />
      <input type="hidden" name={`${name}_suit`} value={card.suit} disabled={disabled} />
      <button ref={trigger} className={`card-picker pcard${card.rank ? '' : ' card-picker-empty'}`} type="button"
        aria-label={`Выбрать карту ${label}${card.rank ? `, ${card.rank}${card.suit ? suits[card.suit] : ' без масти'}` : ''}`}
        aria-expanded={open} aria-controls={open ? id : undefined} disabled={disabled}
        onClick={event => {
          setSide(null)
          setPlacement(open ? null : menuPosition(event.currentTarget))
        }}
      >
        {card.rank ? card.suit ? <PlayingCard card={`${card.rank}${card.suit}`} /> : <PlayingCard rank={card.rank} />
          : <span aria-hidden="true">+<small>♢</small></span>}
      </button>
      {open && createPortal(
        <div ref={popup} id={id} className="card-menu" style={placement} role="group" aria-label={`Карты для ${label}`}>
          <div className="card-menu-ranks" style={{ maxHeight: placement.maxHeight }}
            onScroll={() => { window.clearTimeout(timer.current); setSide(null) }}>
            {ranks.map(rank => {
              const sameRank = otherCards.filter(other => other.rank === rank)
              const unavailable = sameRank.length >= 4
              const active = side?.rank === rank
              return (
                <div key={rank} className="card-menu-row" data-active={active || rank === card.rank}
                  onPointerEnter={event => {
                    if (event.pointerType !== 'mouse') return
                    window.clearTimeout(timer.current)
                    if (unavailable || active) return
                    const row = event.currentTarget
                    timer.current = window.setTimeout(() => reveal(rank, row), 2000)
                  }}
                  onPointerLeave={() => window.clearTimeout(timer.current)}>
                  <button type="button" className="card-menu-rank" aria-label={`${rank} без масти`}
                    aria-pressed={rank === card.rank && !card.suit} disabled={unavailable}
                    data-first={rank === firstRank ? '' : undefined} onClick={() => choose({ rank, suit: '' })}
                    onKeyDown={event => {
                      if (event.key !== 'ArrowRight') return
                      event.preventDefault()
                      reveal(rank, event.currentTarget, true)
                    }}>
                    <PlayingCard rank={rank} hideUnknown />
                  </button>
                  <button type="button" className="card-menu-arrow" aria-label={`Масти ${rank}`}
                    aria-expanded={active} aria-controls={active ? `${id}-suits` : undefined} disabled={unavailable}
                    onClick={event => active ? setSide(null) : reveal(rank, event.currentTarget, true)}>
                    <span aria-hidden="true">›</span>
                  </button>
                </div>
              )
            })}
            {card.rank && <button className="card-menu-clear" type="button" onClick={() => choose({ rank: '', suit: '' })}>Очистить</button>}
          </div>
          {side && <div id={`${id}-suits`} className="card-menu-suits" style={{ top: side.offset }} role="group" aria-label={`Выбор масти ${side.rank}`}>
            {suitCodes.map(suit => {
              const next: Card = `${side.rank}${suit}`
              return <button key={suit} type="button" aria-label={`${side.rank}, ${suitNames[suit]}`}
                aria-pressed={card.rank === side.rank && card.suit === suit}
                disabled={otherCards.some(other => other.rank === side.rank && other.suit === suit)}
                onClick={() => choose({ rank: side.rank, suit })}>
                <PlayingCard card={next} />
              </button>
            })}
          </div>}
        </div>,
        document.body,
      )}
    </>
  )
}
