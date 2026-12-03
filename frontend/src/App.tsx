/** Маршруты и auth-gate (§21): сессия от auth-брокера, KC невидим. */

import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { Navigate, Route, Routes } from 'react-router-dom'
import { configureAuthHooks } from '@/api/client'
import { ensureFreshSession, useSession, getAccessToken } from '@/auth/session'
import { ChatPage } from '@/pages/ChatPage'
import { LoginPage } from '@/pages/LoginPage'
import { PhoneCallbackPage } from '@/pages/PhoneCallbackPage'
import { RegisterPage } from '@/pages/RegisterPage'
import { RegisterPhonePage } from '@/pages/RegisterPhonePage'
import { SettingsPage } from '@/pages/SettingsPage'
import { ChatsLayout } from '@/components/ChatsLayout'
import { CallOverlay } from '@/components/CallOverlay'
import { connectWs, disconnectWs } from '@/realtime/ws'
import { WsEventsBridge } from '@/components/WsEventsBridge'

function AuthGate({ children }: { children: React.ReactNode }) {
  const authenticated = useSession((s) => Boolean(s.accessToken))
  const queryClient = useQueryClient()
  // boot: восстановление сессии из sessionStorage + refresh, если токен истёк
  const [booted, setBooted] = useState(false)

  useEffect(() => {
    void ensureFreshSession().finally(() => setBooted(true))
  }, [])

  // токен → API-клиент (вне React) + renew = refresh через брокера
  useEffect(() => {
    const get = getAccessToken
    configureAuthHooks(get, () => useSession.getState().refreshSingle())
  }, [authenticated])

  useEffect(() => {
    if (authenticated) {
      void connectWs()
      return () => disconnectWs()
    }
  }, [authenticated])

  if (!booted) {
    return (
      <div className="flex h-full items-center justify-center text-muted">Загрузка…</div>
    )
  }

  if (!authenticated) {
    return <Navigate to="/login" replace />
  }

  return (
    <>
      <WsEventsBridge queryClient={queryClient} />
      <CallOverlay />
      {children}
    </>
  )
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/phone-callback" element={<PhoneCallbackPage />} />
      <Route path="/register" element={<RegisterPage />} />
      <Route path="/register-phone" element={<RegisterPhonePage />} />
      <Route
        element={
          <AuthGate>
            <ChatsLayout />
          </AuthGate>
        }
      >
        <Route path="/" element={<ChatPage />} />
        <Route path="/chat/:chatId" element={<ChatPage />} />
        <Route path="/settings" element={<SettingsPage />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}
