import { HashRouter, Navigate, Route, Routes } from 'react-router-dom'
import { routes } from './Routes'
import ChatPage from './pages/ChatPage'
import { AuthProvider, useAuth } from './Auth'
import AuthPage from './pages/AuthPage'

function ProtectedChat() {
  const auth = useAuth()
  if (auth.loading) return <p role="status">Проверяем сессию…</p>
  if (auth.error) return <div role="alert">{auth.error}<button onClick={() => void auth.refresh()}>Повторить</button></div>
  return auth.user ? <ChatPage /> : <Navigate to={routes.login} replace />
}

export default function App() {
  return (
    <AuthProvider><HashRouter>
      <Routes>
        <Route path={routes.chat} element={<ProtectedChat />} />
        <Route path={routes.login} element={<AuthPage key="login" mode="login" />} />
        <Route path={routes.register} element={<AuthPage key="register" mode="register" />} />
        <Route path="*" element={<Navigate to={routes.chat} replace />} />
      </Routes>
    </HashRouter></AuthProvider>
  )
}
