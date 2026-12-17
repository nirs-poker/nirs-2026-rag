import type { Card } from './chatTypes'

export const cardSlots = [
  { name: 'hero_1', label: 'первой карты' },
  { name: 'hero_2', label: 'второй карты' },
  { name: 'flop_1', label: 'первой карты флопа' },
  { name: 'flop_2', label: 'второй карты флопа' },
  { name: 'flop_3', label: 'третьей карты флопа' },
  { name: 'turn', label: 'тёрна' },
  { name: 'river', label: 'ривера' },
] as const

export interface TableState {
  cards: (Card | null)[]
  street: 'preflop' | 'flop' | 'turn' | 'river'
  heroPosition: string
  opponentPosition: string
  potBb: number | null
  bigBlind: number
  bigBlindUnit: 'initial_bb'
  anteBb: number | null
  heroStackBb: number | null
  opponentStackBb: number | null
}

export function readTable(form: FormData): TableState | undefined {
  const value = (name: string) => String(form.get(name) ?? '').trim()
  function amount(name: string) {
    const raw = value(name)
    const number = Number(raw)
    return raw && Number.isFinite(number) ? number : null
  }
  const slots = cardSlots.map(({ name }) => [value(`${name}_rank`), value(`${name}_suit`)] as const)
  const cards = slots.map(([rank, suit]) => rank && suit ? `${rank}${suit}` as Card : null)
  const started = (slot: readonly string[]) => slot.some(Boolean)
  const street = started(slots[6]) ? 'river' : started(slots[5]) ? 'turn'
    : slots.slice(2, 5).some(started) ? 'flop' : 'preflop'
  const heroPosition = value('hero_position')
  const opponentPosition = value('opponent_position')
  const potBb = amount('pot')
  const bigBlind = amount('big_blind') ?? 1
  const anteBb = amount('ante')
  const heroStackBb = amount('hero_stack')
  const opponentStackBb = amount('opponent_stack')
  if (!slots.some(started) && !heroPosition && !opponentPosition && potBb === null && bigBlind === 1 &&
      !anteBb && (heroStackBb === null || heroStackBb === 100) &&
      (opponentStackBb === null || opponentStackBb === 100)) return
  return { cards, street, heroPosition, opponentPosition, potBb, bigBlind, bigBlindUnit: 'initial_bb', anteBb, heroStackBb, opponentStackBb }
}
