import type { AskSource, StylePreferences } from '../api/contracts'

export const ranks = ['A', 'K', 'Q', 'J', 'T', '9', '8', '7', '6', '5', '4', '3', '2'] as const
export const suits = { s: '♠', h: '♥', d: '♦', c: '♣' } as const
export const positions = ['UTG', 'HJ', 'CO', 'BTN', 'SB', 'BB'] as const

export type Suit = keyof typeof suits
export type Rank = typeof ranks[number]
export type Card = `${Rank}${Suit}`

export interface Message {
  id: string
  role: 'user' | 'bot'
  text: string
  status?: string
  heading?: string
  sources?: AskSource[]
  afterHandId?: string
}

export interface HandStep {
  label: string
  quality?: 'opponent' | 'good' | 'miss'
  board: (Card | null)[]
  pot: number | null
  bigBlindInInitialBb?: number
  opponentAction?: string
  hero: string
  opponent: string
}

export interface Hand {
  id: string
  cards: [Card | null, Card | null]
  cardRanks?: (Rank | null)[]
  street?: '' | 'preflop' | 'flop' | 'turn' | 'river'
  holdingClass?: string | null
  heroPosition: string
  opponentPosition: string
  steps: HandStep[]
  stepIndex: number
  open: boolean
  unread?: number
  setup?: { heroStack: number; opponentStack: number; ante: number; actions?: string }
  messages: Message[]
}

export interface Chat {
  id: string
  title: string
  draft: string
  updatedAt?: string
  messagesCursor?: string | null
  loaded?: boolean
  style?: StylePreferences
  messages: Message[]
  hands: Hand[]
  selectedHandId: string | null
}

export interface Workspace {
  chats: Chat[]
  activeChatId: string | null
}

export const formatBB = (value: number) => `${value.toLocaleString('ru-RU')} ББ`
export const cardLabel = (card: Card) => `${card[0]}${suits[card[1] as Suit]}`

