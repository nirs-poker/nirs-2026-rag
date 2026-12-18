import { createAsyncThunk, createSlice } from '@reduxjs/toolkit'
import type { Chat, Hand, Message, Workspace } from '../modules/chatTypes'
import { http, sessionVersion } from '../api/http'
import { questionError } from '../modules/trainerApi'
import type { TableState } from '../modules/tableQuestion'
import { addMessage, createChat, deleteChat, hydrateChat, setDraft } from './chatsSlice'

interface RequestState { pending: boolean; status: string; messageId?: string; pendingHandId?: string | null }
type TrainerState = Record<string, RequestState | undefined>
interface ChatQuestion {
  chatId: string
  handId: string | null
  text: string
  newChat: boolean
  retryId?: string
  table?: { id: string; state: TableState }
}
interface TurnResult { chat: Chat; hand?: Hand; message: Message; userMessage: Message }

function saveTurn(messages: Message[], userMessage: Message, reply: Message) {
  const updated = messages.map(message => message.id === userMessage.id ? { ...message, ...userMessage }
    : message.id === reply.id ? reply : message)
  if (!messages.some(message => message.id === userMessage.id)) updated.push(userMessage)
  if (!messages.some(message => message.id === reply.id)) updated.push(reply)
  return updated
}

export const sendChatQuestion = createAsyncThunk<
  Omit<RequestState, 'pending'>, ChatQuestion,
  { state: { trainer: TrainerState; workspace: Workspace }; rejectValue: string }
>('trainer/sendChatQuestion', async ({ chatId, handId, text, newChat, retryId, table }, { dispatch, getState, signal, rejectWithValue }) => {
  const question = text.trim()
  const error = questionError(question)
  if (error) return rejectWithValue(error)
  if (chatId === 'demo') return rejectWithValue('Для вопроса создайте личный чат. Пример доступен для просмотра.')
  const version = sessionVersion()
  const requestId = retryId ?? crypto.randomUUID()
  const message: Message = { id: requestId, role: 'user', text: question }
  try {
    if (newChat) {
      await http<Chat>('/api/chats', 'POST', { id: chatId, title: 'Новый чат' }, signal)
      if (sessionVersion() !== version) return { status: '' }
      dispatch(createChat({ id: chatId, message: table ? undefined : message }))
    } else if (!retryId) {
      if (table) dispatch(setDraft({ chatId, text: '' }))
      else dispatch(addMessage({ chatId, handId, message }))
    }
    const result = await http<TurnResult>(`/api/chats/${chatId}/messages`, 'POST', { text: question, request_id: requestId, hand_id: handId, table }, signal)
    if (sessionVersion() !== version) return { status: '' }
    const current = getState().workspace.chats.find(chat => chat.id === chatId)
    if (current) {
      const updated = { ...current, title: result.chat.title, style: result.chat.style, updatedAt: result.chat.updatedAt }
      if (result.hand) {
        const existing = current.hands.find(hand => hand.id === result.hand?.id)
        const hand = { ...result.hand, open: existing?.open ?? true, messages: saveTurn(existing?.messages ?? [], result.userMessage, result.message) }
        updated.hands = existing ? current.hands.map(item => item.id === hand.id ? hand : item) : [...current.hands, hand]
        updated.messages = current.messages.filter(message => message.id !== result.userMessage.id)
        if (!existing && !current.selectedHandId) updated.selectedHandId = hand.id
      } else {
        const lastHand = current.hands.at(-1)?.id
        updated.messages = saveTurn(current.messages, { ...result.userMessage, afterHandId: lastHand }, { ...result.message, afterHandId: lastHand })
      }
      dispatch(hydrateChat(updated))
    }
    return { status: '', messageId: result.message.id }
  } catch (e) {
    if (sessionVersion() !== version) return { status: '' }
    try {
      const restored = await http<Chat>(`/api/chats/${chatId}`)
      if (sessionVersion() === version) {
        const selected = getState().workspace.chats.find(chat => chat.id === chatId)?.selectedHandId
        const wanted = selected ?? table?.id
        restored.selectedHandId = restored.hands.find(hand => hand.id === wanted)?.id ?? null
        dispatch(hydrateChat(restored))
      }
    } catch { /* The original error remains visible; no claim that an unsaved question persisted. */ }
    return { status: e instanceof Error ? e.message : 'Запрос не выполнен. Обновите переписку.', messageId: requestId }
  }
}, { condition: ({ chatId, text }, { getState }) => Boolean(text.trim()) && !getState().trainer[chatId]?.pending })

const trainerSlice = createSlice({
  name: 'trainer', initialState: {} as TrainerState,
  reducers: { resetTrainer() { return {} } },
  extraReducers: builder => {
    builder.addCase(sendChatQuestion.pending, (state, { meta }) => {
      state[meta.arg.chatId] = { pending: true, status: 'Сохраняем вопрос и получаем ответ…', messageId: meta.arg.retryId, pendingHandId: meta.arg.handId }
    }).addCase(sendChatQuestion.fulfilled, (state, { meta, payload }) => {
      if (state[meta.arg.chatId]) state[meta.arg.chatId] = { ...payload, pending: false }
    }).addCase(sendChatQuestion.rejected, (state, { meta, payload }) => {
      if (state[meta.arg.chatId]) state[meta.arg.chatId] = { pending: false, status: payload ?? 'Отправка прервана.' }
    }).addCase(deleteChat, (state, { payload }) => { delete state[payload] })
  },
})
export const { resetTrainer } = trainerSlice.actions
export default trainerSlice.reducer
