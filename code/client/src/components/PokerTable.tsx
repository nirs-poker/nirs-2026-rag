import type { ReactNode } from 'react'
import dealer from '../../img/dealer.png'
import opponentImage from '../../img/opponent.png'
import { suits, type Card, type Hand, type Rank, type Suit } from '../modules/chatTypes'
import { ProfileAvatar } from './ProfileAvatar'

export function PlayingCard({ card, rank, hideUnknown }: (
  { card: Card; rank?: never } | { card?: never; rank: string }
) & { hideUnknown?: boolean }) {
  const suit = card?.[1] as Suit | undefined
  const value = card?.[0] ?? rank
  return (
    <span className={`pcard${suit === 'h' || suit === 'd' ? ' r' : ''}`} title={suit ? undefined : 'Масть не указана'}>
      {value === 'T' ? '10' : value}{(suit || !hideUnknown) && <small>{suit ? suits[suit] : '?'}</small>}
    </span>
  )
}

export function HoleCards({ cards, cardRanks, holdingClass }: Pick<Hand, 'cards' | 'cardRanks' | 'holdingClass'>) {
  return cards.map((card, index) => {
    if (card) return <PlayingCard key={index} card={card} />
    const rank = cardRanks?.[index] ?? holdingClass?.[index]
    return rank ? <PlayingCard key={index} rank={rank} /> : <span key={index} className="slot" aria-hidden="true" />
  })
}

interface Props {
  board?: (Card | null)[]
  boardRanks?: (Rank | null)[]
  renderBoardSlot?: (index: number) => ReactNode
  pot: ReactNode
  cards: ReactNode
  hero: ReactNode
  opponent: ReactNode
  dealerPosition?: string
  setup?: boolean
}

export function PokerTable({ board = [], boardRanks, renderBoardSlot, pot, cards, hero, opponent, dealerPosition, setup = false }: Props) {
  const streets = [
    { name: 'Флоп', from: 0, count: 3 },
    { name: 'Тёрн', from: 3, count: 1 },
    { name: 'Ривер', from: 4, count: 1 },
  ]
  return (
    <div className={setup ? 'scene empty-table' : 'scene'} role="group" aria-label="Покерный стол">
      <div className="poker-table">
        <div className="felt">
          <div className="bet-line" />
          {pot}
          <div className="board">
            {streets.map(({ name, from, count }) => (
              <div className="street" key={name}>
                <div className="street-slots">
                  {Array.from({ length: count }, (_, index) => {
                    if (renderBoardSlot) return renderBoardSlot(from + index)
                    const card = board[from + index]
                    const rank = boardRanks?.[from + index]
                    if (card) return <PlayingCard key={index} card={card} />
                    if (rank) return <PlayingCard key={index} rank={rank} />
                    return <span key={index} className="slot" aria-hidden="true" />
                  })}
                </div>
                <div className="street-name">{name}</div>
              </div>
            ))}
          </div>
          {setup && <div className="dealer-btn setup-dealer-hero" title="Баттон у вас">D</div>}
          {setup && <div className="dealer-btn setup-dealer-opp" title="Баттон у соперника">D</div>}
          {!setup && dealerPosition && <div className={`dealer-btn ${dealerPosition === 'hero' ? 'dealer-hero' : ''}`} title="Баттон">D</div>}
          <div className="opp-cards" aria-label="Карты соперника закрыты" role="img"><span className="back" /><span className="back" /></div>
          <div className="hero-box" role="group" aria-label="Ваши карты">{cards}</div>
        </div>
        <div className="seat s-dealer"><img className="figure" src={dealer} alt="" /><div><b>Дилер</b></div></div>
        <div className="seat s-hero hero"><ProfileAvatar className="ava-me" />{hero}</div>
        <div className="seat s-opp"><img className="figure" src={opponentImage} alt="" />{opponent}</div>
      </div>
    </div>
  )
}
