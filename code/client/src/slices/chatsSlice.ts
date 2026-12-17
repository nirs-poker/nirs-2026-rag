import { createSlice, type PayloadAction } from '@reduxjs/toolkit'
import type { StylePreferences } from '../api/contracts'
import type { Message } from '../modules/chatTypes'
import { demoWorkspace } from '../modules/demo'
import type { Chat, Workspace } from '../modules/chatTypes'

const chatsSlice = createSlice({
  name: 'workspace',
  initialState: { chats: [], activeChatId: null } as Workspace,
  reducers: {
    resetWorkspace() { return { chats: [], activeChatId: null } },
    loadChatList(state, { payload }: PayloadAction<Chat[]>) {
      const loaded = payload.map(chat => state.chats.find(existing => existing.id === chat.id) ?? chat)
      state.chats = [...state.chats.filter(chat => chat.id !== 'demo' && !payload.some(item => item.id === chat.id)), ...loaded, ...demoWorkspace().chats]
    },
    appendChatList(state, { payload }: PayloadAction<Chat[]>) {
      for (const chat of payload) if (!state.chats.some(item => item.id === chat.id)) state.chats.splice(Math.max(0, state.chats.length - 1), 0, chat)
    },
    hydrateChat(state, { payload }: PayloadAction<Chat>) {
      const existing = state.chats.find(chat => chat.id === payload.id)
      if (existing) Object.assign(existing, payload, { draft: existing.draft, loaded: true })
      else state.chats.unshift({ ...payload, loaded: true })
    },
    prependMessages(state, { payload: page }: PayloadAction<Chat>) {
      const chat = state.chats.find(chat => chat.id === page.id)
      if (!chat) return
      for (const older of page.hands) {
        const hand = chat.hands.find(hand => hand.id === older.id)
        if (hand) hand.messages = [...older.messages.filter(message => !hand.messages.some(m => m.id === message.id)), ...hand.messages]
      }
      chat.hands = [...page.hands.filter(hand => !chat.hands.some(current => current.id === hand.id)), ...chat.hands]
      chat.messages = [...page.messages.filter(message => !chat.messages.some(m => m.id === message.id)), ...chat.messages]
      chat.messagesCursor = page.messagesCursor
    },
    createChat(state, { payload: { id, message } }: PayloadAction<{ id: string; message?: Message }>) {
      state.chats.unshift({ id, title: 'Новый чат', draft: '', messages: message ? [message] : [], hands: [], selectedHandId: null })
      state.activeChatId = id
    },
    setChatStyle(state, { payload }: PayloadAction<{ chatId: string; style: StylePreferences }>) {
      const chat = state.chats.find(chat => chat.id === payload.chatId)
      if (chat) chat.style = payload.style
    },
    openChat(state, { payload: id }: PayloadAction<string>) {
      if (state.chats.some(chat => chat.id === id)) state.activeChatId = id
    },
    openNewDraft(state) {
      state.activeChatId = null
    },
    renameChat(state, { payload: { id, title } }: PayloadAction<{ id: string; title: string }>) {
      const chat = state.chats.find(chat => chat.id === id)
      if (chat && title.trim()) chat.title = title.trim()
    },
    deleteChat(state, { payload: id }: PayloadAction<string>) {
      state.chats = state.chats.filter(chat => chat.id !== id)
      if (state.activeChatId === id) state.activeChatId = state.chats[0]?.id ?? null
    },
    setDraft(state, { payload: { chatId, text } }: PayloadAction<{ chatId: string; text: string }>) {
      const chat = state.chats.find(chat => chat.id === chatId)
      if (chat) chat.draft = text
    },
    addMessage(state, { payload: { chatId, handId, message } }: PayloadAction<{ chatId: string; handId: string | null; message: Message }>) {
      const chat = state.chats.find(chat => chat.id === chatId)
      if (!chat) return
      const hand = chat.hands.find(hand => hand.id === handId)
      if (handId !== null && !hand) return
      if (hand) {
        hand.messages.push(message)
      } else {
        chat.messages.push({ ...message, afterHandId: chat.hands.at(-1)?.id })
      }
      if (message.role === 'user') {
        chat.draft = ''
        if (hand) hand.open = true
      }
    },
    selectHand(state, { payload: { chatId, handId } }: PayloadAction<{ chatId: string; handId: string }>) {
      const chat = state.chats.find(chat => chat.id === chatId)
      if (chat?.hands.some(hand => hand.id === handId)) chat.selectedHandId = handId
    },
    leaveHand(state, { payload: chatId }: PayloadAction<string>) {
      const chat = state.chats.find(chat => chat.id === chatId)
      if (chat) chat.selectedHandId = null
    },
    setHandOpen(state, { payload: { chatId, handId, open } }: PayloadAction<{ chatId: string; handId: string; open: boolean }>) {
      const hand = state.chats.find(chat => chat.id === chatId)?.hands.find(hand => hand.id === handId)
      if (hand) hand.open = open
    },
    setStep(state, { payload: { chatId, handId, index } }: PayloadAction<{ chatId: string; handId: string; index: number }>) {
      const hand = state.chats.find(chat => chat.id === chatId)?.hands.find(hand => hand.id === handId)
      if (hand && index >= 0 && index < hand.steps.length) hand.stepIndex = index
    },
  },
})

export const { resetWorkspace, loadChatList, appendChatList, hydrateChat, prependMessages, setChatStyle, createChat, openChat, openNewDraft, renameChat, deleteChat, setDraft, addMessage, selectHand, leaveHand, setHandOpen, setStep } = chatsSlice.actions
export default chatsSlice.reducer
