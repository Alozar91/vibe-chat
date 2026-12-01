/** Колбэк входа по телефону (§20). KC редиректит сюда с кодом клиента
 * frontend-phone — этот код не обменивается: KC-сессия уже установлена
 * звонком, поэтому страница сразу запускает обычный вход основного клиента
 * (auth-cookie на KC проходит мгновенно) → /login?code= → штатный флоу.
 * Если KC-сессии нет (например, пользователь в другом браузере) — KC покажет
 * обычную форму логина, пользователь войдёт паролем.
 */

import { useEffect, useRef } from 'react'
import { useAuth } from 'react-oidc-context'
import { Navigate, useNavigate } from 'react-router-dom'
import { LoaderCircle } from 'lucide-react'

export function PhoneCallbackPage() {
  const auth = useAuth()
  const navigate = useNavigate()
  const isPhoneCallback = window.location.search.includes('code=')
  const started = useRef(false)

  useEffect(() => {
    if (!isPhoneCallback || started.current || auth.isLoading) return
    started.current = true
    // убрать чужой для основного клиента code/state из URL
    window.history.replaceState({}, document.title, window.location.pathname)
    if (auth.isAuthenticated) {
      navigate('/', { replace: true })
      return
    }
    void auth.signinRedirect()
  }, [isPhoneCallback, auth, navigate])

  if (!isPhoneCallback) return <Navigate to="/login" replace />

  return (
    <div className="flex h-full items-center justify-center">
      <div className="flex flex-col items-center gap-3 text-muted">
        <div className="flex items-center gap-2">
          <LoaderCircle className="size-4 animate-spin" />
          Вход по телефону подтверждён — завершаем…
        </div>
        {auth.error && (
          <a href={window.location.pathname.replace('phone-callback', 'login')} className="text-accent hover:underline">
            Продолжить вручную
          </a>
        )}
      </div>
    </div>
  )
}
