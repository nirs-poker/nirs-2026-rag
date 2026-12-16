import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import { http, HttpError, setCsrfToken } from './api/http'
import { useAppDispatch } from './store'
import { resetWorkspace } from './slices/chatsSlice'
import { clearChatView, setStorageUser } from './modules/sessionStorage'
import { resetTrainer } from './slices/trainerSlice'

export interface User { id: string; name: string; email: string; highlightTerms: boolean }
interface Session { user: User; csrfToken: string }
interface AuthState {
  user: User | null
  loading: boolean
  error: string
  refresh: () => Promise<void>
  authenticate: (register: boolean, data: unknown) => Promise<void>
  logout: () => Promise<void>
}
const Context = createContext<AuthState>(null!)
export const useAuth = () => useContext(Context)

export function AuthProvider({ children }: { children: ReactNode }) {
  const dispatch = useAppDispatch()
  const sequence = useRef(0)
  const [user, setUser] = useState<User | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const clear = useCallback(() => {
    sequence.current++; setUser(null); setCsrfToken(''); dispatch(resetWorkspace()); dispatch(resetTrainer())
    clearChatView(); setStorageUser('')
  }, [dispatch])
  const refresh = useCallback(async () => {
    const version = ++sequence.current
    setLoading(true); setError('')
    try {
      const session = await http<Session>('/api/me')
      if (sequence.current !== version) return
      setUser(session.user); setCsrfToken(session.csrfToken); setStorageUser(session.user.id)
    } catch (e) {
      if (sequence.current !== version) return
      clear(); setLoading(false)
      if (!(e instanceof HttpError && e.status === 401)) setError(e instanceof Error ? e.message : 'Сервер недоступен.')
    } finally { if (sequence.current === version) setLoading(false) }
  }, [clear])
  useEffect(() => { void refresh() }, [refresh])
  useEffect(() => {
    const expired = () => { clear(); setLoading(false) }
    window.addEventListener('poker-auth-expired', expired)
    return () => window.removeEventListener('poker-auth-expired', expired)
  }, [clear])
  async function authenticate(register: boolean, data: unknown) {
    const session = await http<Session>(`/api/auth/${register ? 'register' : 'login'}`, 'POST', data)
    clear(); setError(''); setLoading(false); setUser(session.user); setCsrfToken(session.csrfToken); setStorageUser(session.user.id)
  }
  async function logout() { await http('/api/auth/logout', 'POST'); clear() }
  return <Context.Provider value={{ user, loading, error, refresh, authenticate, logout }}>{children}</Context.Provider>
}
