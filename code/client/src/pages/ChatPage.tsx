import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { ChatSidebar } from '../components/ChatSidebar'
import { ChatFeed } from '../components/ChatFeed'
import { Composer } from '../components/Composer'
import { HandTable } from '../components/HandTable'
import { TableSetup } from '../components/TableSetup'
import { http, sessionVersion } from '../api/http'
import { useAuth } from '../Auth'
import type { Chat } from '../modules/chatTypes'
import { loadChatView, saveChatView, savedChatId } from '../modules/sessionStorage'
import { readTable } from '../modules/tableQuestion'
import { appendChatList, hydrateChat, loadChatList, prependMessages, deleteChat, leaveHand, openChat, openNewDraft, renameChat, selectHand, setDraft, setHandOpen, setStep } from '../slices/chatsSlice'
import { sendChatQuestion } from '../slices/trainerSlice'
import { useAppDispatch, useAppSelector } from '../store'
import '../../css/chat.css'
import './ChatPage.css'

function ChatView({ chat, isNew, openVersion, onDraft }: {
  chat: Chat
  isNew: boolean
  openVersion: number
  onDraft: (text: string) => void
}) {
  const dispatch = useAppDispatch()
  const viewId = isNew ? null : chat.id
  const [initialView] = useState(() => openVersion === 0 ? loadChatView(viewId) : null)
  const [handEndToReveal, setHandEndToReveal] = useState<string | null>(null)
  const [setupMinHeight, setSetupMinHeight] = useState(initialView?.setupMinHeight)
  const [returnVisible, setReturnVisible] = useState(false)
  const request = useAppSelector(state => state.trainer[chat.id])
  const messageId = request?.messageId
  const feed = useRef<HTMLDivElement>(null)
  const table = useRef<HTMLElement>(null)
  const tableForm = useRef<HTMLFormElement>(null)
  const [olderError, setOlderError] = useState('')
  const [olderLoading, setOlderLoading] = useState(false)
  async function older() {
    if (!chat.messagesCursor || olderLoading) return
    setOlderLoading(true); setOlderError('')
    const version = sessionVersion()
    try {
      const page = await http<Chat>(`/api/chats/${chat.id}/messages?before=${encodeURIComponent(chat.messagesCursor)}`)
      if (version === sessionVersion()) dispatch(prependMessages(page))
    } catch (e) { setOlderError(e instanceof Error ? e.message : 'История не загружена.') }
    finally { setOlderLoading(false) }
  }
  const hand = chat.hands.find(hand => hand.id === chat.selectedHandId)

  useEffect(() => {
    const root = feed.current
    const target = table.current
    if (!root || !target) return
    const scene = target.querySelector('.scene')
    if (!scene) return
    const observer = new IntersectionObserver(([entry]) => {
      setReturnVisible(!entry.isIntersecting && entry.boundingClientRect.bottom <= (entry.rootBounds?.top ?? 0))
    }, { root })
    observer.observe(scene)
    return () => observer.disconnect()
  }, [hand?.id])

  useLayoutEffect(() => {
    if (!handEndToReveal || hand?.id !== handEndToReveal || !hand.open) return
    document.getElementById(handEndToReveal)?.scrollIntoView({ block: 'end' })
    setHandEndToReveal(null)
  }, [handEndToReveal, hand?.id, hand?.open])

  useLayoutEffect(() => {
    if (!messageId) return
    const message = document.getElementById(`message-${messageId}`)
    const thread = message?.closest('.hand-thread')
    if (thread && !thread.matches('[open][data-selected]')) return
    message?.scrollIntoView({ block: 'nearest' })
  }, [messageId])

  useLayoutEffect(() => {
    const root = feed.current
    if (!root) return
    if (openVersion === 0 && initialView && initialView.chatId === viewId) {
      root.scrollTo({ top: initialView.scrollTop, behavior: 'instant' })
    } else if (!isNew) {
      root.scrollTo({ top: root.scrollHeight, behavior: 'instant' })
    }
  }, [initialView, isNew, openVersion, viewId])

  useEffect(() => {
    function saveView() {
      const root = feed.current
      if (!root) return
      saveChatView({
        chatId: viewId,
        scrollTop: root.scrollTop,
        setupOpen: root.querySelector('details.table-placeholder[open]') !== null,
        setupMinHeight,
        selectedHandId: chat.selectedHandId,
      })
    }
    window.addEventListener('pagehide', saveView)
    return () => window.removeEventListener('pagehide', saveView)
  }, [viewId, setupMinHeight, chat.selectedHandId])

  function send() {
    const form = tableForm.current
    const state = form?.closest('details')?.open ? readTable(new FormData(form)) : undefined
    const question = { chatId: chat.id, handId: chat.selectedHandId, text: chat.draft, newChat: isNew }
    void dispatch(sendChatQuestion({ ...question, table: state ? { id: crypto.randomUUID(), state } : undefined }))
  }

  function goToHandEnd() {
    if (!hand) return
    if (hand.open) document.getElementById(hand.id)?.scrollIntoView({ block: 'end' })
    else {
      setHandEndToReveal(hand.id)
      dispatch(setHandOpen({ chatId: chat.id, handId: hand.id, open: true }))
    }
  }

  function chooseHand(id: string) {
    setHandEndToReveal(id)
    setSetupMinHeight(undefined)
    dispatch(selectHand({ chatId: chat.id, handId: id }))
  }

  function exitHand() {
    setSetupMinHeight(table.current?.getBoundingClientRect().height)
    dispatch(leaveHand(chat.id))
    setHandEndToReveal(null)
    setReturnVisible(false)
  }

  return (
    <main className="main">
      <header className="topbar">
        <h2>{chat.title}</h2>
      </header>
      <div className="scroll" ref={feed}>
        <div className="floor">
          {hand
            ? <HandTable
                hand={hand}
                sectionRef={table}
                onStep={index => dispatch(setStep({ chatId: chat.id, handId: hand.id, index }))}
                onGoToHand={goToHandEnd}
              />
            : <div style={{ minHeight: setupMinHeight }}><TableSetup showEmptyTable={chat.hands.length > 0 || initialView?.setupOpen === true} formRef={tableForm} /></div>}
          {chat.messagesCursor && <button disabled={olderLoading} onClick={() => void older()}>Более ранние сообщения</button>}
          {olderError && <p role="alert">{olderError}</p>}
          <ChatFeed
            chat={chat}
            pendingHandId={request?.pending ? request.pendingHandId ?? null : undefined}
            onRetry={(message, handId) => void dispatch(sendChatQuestion({ chatId: chat.id, handId, text: message.text, newChat: false, retryId: message.id }))}
            onSelect={chooseHand}
            onToggle={(id, open) => dispatch(setHandOpen({ chatId: chat.id, handId: id, open }))}
          />
        </div>
      </div>
      <Composer
        draft={chat.draft}
        status={request?.status || ''}
        pending={Boolean(request?.pending) || chat.id === 'demo'}
        returnVisible={Boolean(hand && returnVisible)}
        onLeaveHand={hand ? exitHand : undefined}
        onDraft={onDraft}
        onSubmit={send}
        onReturn={() => {
          table.current?.scrollIntoView({ block: 'start' })
          table.current?.focus({ preventScroll: true })
        }}
      />
    </main>
  )
}

function createChatDraft(): Chat {
  return { id: crypto.randomUUID(), title: 'Новый чат', draft: '', messages: [], hands: [], selectedHandId: null }
}

export default function ChatPage() {
  const auth = useAuth()
  const dispatch = useAppDispatch()
  const { chats, activeChatId } = useAppSelector(state => state.workspace)
  const [newChat, setNewChat] = useState<Chat | null>(() => activeChatId === null ? createChatDraft() : null)
  const [openVersion, setOpenVersion] = useState(0)
  const draftSaved = newChat !== null && chats.some(chat => chat.id === newChat.id)
  const draft = draftSaved ? null : newChat
  const chat = draft ?? chats.find(chat => chat.id === activeChatId)
  const [storageError, setStorageError] = useState(false)
  const [networkError, setNetworkError] = useState('')
  const [chatCursor, setChatCursor] = useState<string | null>(null)
  const [loadingPage, setLoadingPage] = useState(false)
  useEffect(() => {
    let active = true
    http<{ items: Chat[]; nextCursor: string | null }>('/api/chats').then(async page => {
      if (!active) return
      dispatch(loadChatList(page.items)); setChatCursor(page.nextCursor)
      const saved = savedChatId()
      if (saved) {
        if (saved !== 'demo') {
          const loaded = await http<Chat>(`/api/chats/${saved}`)
          if (!active) return
          const selected = loadChatView(saved)?.selectedHandId
          if (selected === null || loaded.hands.some(hand => hand.id === selected)) {
            loaded.selectedHandId = selected ?? null
          }
          dispatch(hydrateChat(loaded))
        }
        if (active) { dispatch(openChat(saved)); setNewChat(null) }
      }
    }).catch(e => { if (active) setNetworkError(e.message) })
    return () => { active = false }
  }, [auth.user?.id, dispatch])
  async function remote(action: () => Promise<void>) {
    setNetworkError('')
    try { await action() } catch (e) { setNetworkError(e instanceof Error ? e.message : 'Не удалось сохранить изменение.') }
  }
  async function moreChats() {
    if (!chatCursor || loadingPage) return
    setLoadingPage(true)
    try { await remote(async () => {
      const version = sessionVersion()
      const page = await http<{ items: Chat[]; nextCursor: string | null }>(`/api/chats?before=${encodeURIComponent(chatCursor)}`)
      if (version === sessionVersion()) { dispatch(appendChatList(page.items)); setChatCursor(page.nextCursor) }
    }) } finally { setLoadingPage(false) }
  }

  useEffect(() => {
    if (draftSaved) setNewChat(null)
  }, [draftSaved])

  useEffect(() => {
    const showError = () => setStorageError(true)
    window.addEventListener('poker-storage-error', showError)
    return () => window.removeEventListener('poker-storage-error', showError)
  }, [])

  return (
    <>
      <div className="app">
        <ChatSidebar
          chats={chats}
          activeId={draft ? null : activeChatId}
          onCreate={() => {
            setNewChat(current => current ?? createChatDraft())
            dispatch(openNewDraft())
          }}
          onOpen={id => {
            setNewChat(null)
            void remote(async () => {
              const version = sessionVersion()
              if (id !== 'demo') {
                const loaded = await http<Chat>(`/api/chats/${id}`)
                if (version !== sessionVersion()) return
                dispatch(hydrateChat(loaded))
              }
              dispatch(openChat(id)); setOpenVersion(version => version + 1)
            })
          }}
          onRename={(id, title) => {
            const value = window.prompt('Название чата', title)
            if (value?.trim()) void remote(async () => {
              const chat = await http<Chat>(`/api/chats/${id}`, 'PATCH', { title: value.trim().slice(0, 120) })
              dispatch(renameChat({ id, title: chat.title }))
            })
          }}
          onDelete={id => {
            if (window.confirm('Удалить чат со всеми сообщениями и раздачами?')) void remote(async () => { await http(`/api/chats/${id}`, 'DELETE'); dispatch(deleteChat(id)) })
          }}
        />
        {chat ? (
          <ChatView
            chat={chat}
            key={chat.id}
            isNew={draft !== null}
            openVersion={openVersion}
            onDraft={text => {
              if (draft) setNewChat({ ...draft, draft: text })
              else dispatch(setDraft({ chatId: chat.id, text }))
            }}
          />
        ) : <main className="main"><header className="topbar"><h2>Чаты</h2></header></main>}
      </div>
      {chatCursor && <button disabled={loadingPage} onClick={() => void moreChats()}>Ещё чаты</button>}
      {networkError && <p role="alert">{networkError}</p>}
      {storageError && <p className="storage-error" role="alert">Не удалось сохранить изменения в этой вкладке.</p>}
    </>
  )
}
