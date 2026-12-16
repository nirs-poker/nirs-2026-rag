import { createAsyncThunk, createSlice } from '@reduxjs/toolkit'
import type { Chat, Message, Workspace } from '../modules/chatTypes'
import { http, sessionVersion } from '../api/http'
import { questionError } from '../modules/trainerApi'
import { addMessage, createChat, deleteChat, hydrateChat } from './chatsSlice'

interface RequestState { pending: boolean; status: string; messageId?: string }
type TrainerState = Record<string, RequestState | undefined>
interface ChatQuestion { chatId: string; handId: string | null; text: string; newChat: boolean; retryId?: string }
interface TurnResult { chat: Chat; message: Message; userMessage: Message }

export const sendChatQuestion = createAsyncThunk<
  Omit<RequestState, 'pending'>, ChatQuestion,
  { state: { trainer: TrainerState; workspace: Workspace }; rejectValue: string }
>('trainer/sendChatQuestion', async ({ chatId, handId, text, newChat, retryId }, { dispatch, getState, signal, rejectWithValue }) => {
  const question = text.trim()
  const error = questionError(question)
  if (error) return rejectWithValue(error)
  if (chatId === 'demo' || handId !== null) return rejectWithValue('Для вопроса создайте личный чат. Пример доступен для просмотра.')
  const version = sessionVersion()
  const requestId = retryId ?? crypto.randomUUID()
  try {
    if (newChat) {
      await http<Chat>('/api/chats', 'POST', { id: chatId, title: 'Новый чат' }, signal)
      if (sessionVersion() !== version) return { status: '' }
      dispatch(createChat({ id: chatId, message: { id: requestId, role: 'user', text: question } }))
    } else if (!retryId) {
      dispatch(addMessage({ chatId, handId: null, message: { id: requestId, role: 'user', text: question } }))
    }
    const result = await http<TurnResult>(`/api/chats/${chatId}/messages`, 'POST', { text: question, request_id: requestId }, signal)
    if (sessionVersion() !== version) return { status: '' }
    const current = getState().workspace.chats.find(chat => chat.id === chatId)
    if (current) {
      const messages = current.messages.map(message => message.id === requestId ? result.userMessage : message.id === result.message.id ? result.message : message)
      if (!messages.some(message => message.id === requestId)) messages.push(result.userMessage)
      if (!messages.some(message => message.id === result.message.id)) messages.push(result.message)
      dispatch(hydrateChat({ ...current, title: result.chat.title, style: result.chat.style, updatedAt: result.chat.updatedAt, messages }))
    }
    return { status: '', messageId: result.message.id }
  } catch (e) {
    if (sessionVersion() !== version) return { status: '' }
    try {
      const restored = await http<Chat>(`/api/chats/${chatId}`)
      if (sessionVersion() === version) dispatch(hydrateChat(restored))
    } catch { /* The original error remains visible; no claim that an unsaved question persisted. */ }
    return { status: e instanceof Error ? e.message : 'Запрос не выполнен. Обновите переписку.', messageId: requestId }
  }
}, { condition: ({ chatId, text }, { getState }) => Boolean(text.trim()) && !getState().trainer[chatId]?.pending })

const trainerSlice = createSlice({
  name: 'trainer', initialState: {} as TrainerState,
  reducers: { resetTrainer() { return {} } },
  extraReducers: builder => {
    builder.addCase(sendChatQuestion.pending, (state, { meta }) => {
      state[meta.arg.chatId] = { pending: true, status: 'Сохраняем вопрос и получаем ответ…', messageId: meta.arg.retryId }
    }).addCase(sendChatQuestion.fulfilled, (state, { meta, payload }) => {
      if (state[meta.arg.chatId]) state[meta.arg.chatId] = { ...payload, pending: false }
    }).addCase(sendChatQuestion.rejected, (state, { meta, payload }) => {
      if (state[meta.arg.chatId]) state[meta.arg.chatId] = { pending: false, status: payload ?? 'Отправка прервана.' }
    }).addCase(deleteChat, (state, { payload }) => { delete state[payload] })
  },
})
export const { resetTrainer } = trainerSlice.actions
export default trainerSlice.reducer
