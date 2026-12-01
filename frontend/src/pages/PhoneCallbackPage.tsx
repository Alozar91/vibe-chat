/** Колбэк входа по телефону (§20). KC редиректит сюда с кодом клиента
 * frontend-phone — этот код не обменивается: KC-сессия уже установлена
 * звонком, поэтому страница сразу запускает обычный вход основного клиента
 * (auth-cookie на KC проходит мгновенно) → /login?code= → штатный флоу.
 * Если KC-сессии нет (например, пользователь в другом браузере) — KC покажет
 * обычную форму логина, пользователь войдёт паролем.
 */

import { useEffect, useRef } from 'react'
import { useAuth } from 'react-oidc-context'
import { Navigate } from 'react-router-dom'
import { LoaderCircle } from 'lucide-react'

export function PhoneCallbackPage() {
  const auth = useAuth()
  const isPhoneCallback = window.location.search.includes('code=')
  const started = useRef(false)

  useEffect(() => {
    if (!isPhoneCallback || started.current) return
    started.current = true
    // убрать чужие для основного клиента code/state из URL
    window.history.replaceState({}, document.title, window.location.pathname)
    if (!auth.isLoading) void auth.signinRedirect()
  }, [isPhoneCallback, auth])

  if (!isPhoneCallback) return <Navigate to="/login" replace />

  return (
    <div className="flex h-full items-center justify-center">
      <div className="flex items-center gap-2 text-muted">
        <LoaderCircle className="size-4 animate-spin" />
        Вход по телефону подтверждён — завершаем…
      </div>
    </div>
  )
}
