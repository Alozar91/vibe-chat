/** Страница входа (§21): логин/пароль в собственной форме — auth-брокер
 * бэкенда. Keycloak невидим: никаких редиректов. Кнопки телефонного входа —
 * до W5 (§21.3) через KC-редирект (§20).
 */

import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Link } from 'react-router-dom'
import { MessageSquare, Phone, Smartphone } from 'lucide-react'
import { signinPhoneRedirect } from '@/auth/oidc'
import { useSession } from '@/auth/session'
import { getJoinCode, setJoinCode } from '@/auth/join'

// Раздача APK мобильного клиента (Docs/mobile-release.md §8): статический файл
// рядом с SPA (системный nginx, /chat/downloads/), имя стабильное — админ
// подменяет файл при новом релизе. Относительный путь — работает на любом
// self-host с тем же раскладом; файла нет → 404 (админ не выложил APK).
const APK_URL = `${import.meta.env.BASE_URL.replace(/\/$/, '')}/downloads/vibe-chat-latest.apk`

function errorText(err: Error & { status?: number }): string {
  switch (err.status) {
    case 401:
      return 'Неверный логин или пароль'
    case 403:
      return err.message === 'account_not_set_up'
        ? 'Аккаунт не активирован — завершите настройку учётной записи'
        : err.message === 'account_disabled'
          ? 'Аккаунт отключён'
          : 'Доступ запрещён (кодовое слово?)'
    case 429:
      return 'Слишком много попыток — подождите минуту'
    case 502:
      return 'Сервис аутентификации недоступен, попробуйте позже'
    case 503:
      return 'Вход не настроен на сервере (нет секрета брокера)'
    default:
      return err.message || 'Ошибка входа'
  }
}

export function LoginPage() {
  const navigate = useNavigate()
  const login = useSession((s) => s.login)
  const authenticated = useSession((s) => Boolean(s.accessToken))

  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [needJoin, setNeedJoin] = useState(false)
  const [joinCode, setJoinCodeState] = useState(getJoinCode())

  const submit = async () => {
    setBusy(true)
    setError(null)
    try {
      setJoinCode(joinCode)
      await login(username, password)
      navigate('/', { replace: true })
    } catch (e) {
      const err = e as Error & { status?: number }
      setNeedJoin(err.status === 403 && err.message === 'join_code_required')
      setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="flex h-full items-center justify-center">
      <div className="w-[360px] rounded-xl border border-border bg-panel p-8">
        <div className="mb-6 flex flex-col items-center gap-2">
          <MessageSquare className="size-10 text-accent" />
          <h1 className="text-lg font-semibold">Vibe Chat</h1>
        </div>
        {error && (
          <div className="mb-4 rounded-lg bg-red-500/10 px-3 py-2 text-sm text-red-400">{error}</div>
        )}
        <form
          onSubmit={(e) => {
            e.preventDefault()
            void submit()
          }}
          className="flex flex-col gap-3"
        >
          {needJoin ? (
            <input
              value={joinCode}
              onChange={(e) => setJoinCodeState(e.target.value)}
              placeholder="Кодовое слово сервера"
              className="w-full rounded-lg border border-border bg-panel-2 px-3 py-2 text-sm outline-none focus:border-accent"
            />
          ) : null}
          <input
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            autoComplete="username"
            placeholder="Логин"
            className="w-full rounded-lg border border-border bg-panel-2 px-3 py-2 text-sm outline-none focus:border-accent"
          />
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete="current-password"
            placeholder="Пароль"
            className="w-full rounded-lg border border-border bg-panel-2 px-3 py-2 text-sm outline-none focus:border-accent"
          />
          <button
            type="submit"
            disabled={busy || !username || !password}
            className="rounded-lg bg-accent py-2 text-sm font-medium text-white hover:bg-accent-hover disabled:opacity-50"
          >
            {busy ? 'Вход…' : 'Войти'}
          </button>
          <button
            type="button"
            onClick={() => signinPhoneRedirect()}
            className="flex items-center justify-center gap-2 rounded-lg border border-border py-2 text-sm text-muted hover:border-accent hover:text-text"
          >
            <Phone className="size-4" />
            Войти по телефону
          </button>
          <Link
            to="/register"
            className="rounded-lg border border-border py-2 text-center text-sm text-muted hover:border-accent hover:text-text"
          >
            Зарегистрироваться
          </Link>
          <Link
            to="/register-phone"
            className="flex items-center justify-center gap-2 rounded-lg border border-border py-2 text-sm text-muted hover:border-accent hover:text-text"
          >
            <Phone className="size-4" />
            Регистрация по номеру
          </Link>
        </form>
        {authenticated ? null : null}
        <a
          href={APK_URL}
          className="mt-6 flex items-center justify-center gap-1.5 text-xs text-muted hover:text-accent"
        >
          <Smartphone className="size-3.5" />
          Скачать приложение для Android (APK)
        </a>
      </div>
    </div>
  )
}
