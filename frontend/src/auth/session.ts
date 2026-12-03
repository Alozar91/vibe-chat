/** Сессия веб-клиента (§21): токены от auth-брокера бэкенда.
 *
 * Keycloak невидим: вход = POST /auth/login, обновление = POST /auth/refresh,
 * выход = POST /auth/logout. Токены — те же KC JWT, но за ними ходит только
 * бэкенд. Хранение — sessionStorage (как раньше store oidc-client-ts):
 * закрытие вкладки = конец сессии.
 */

import { create } from 'zustand'
import { getJoinCode } from './join'

const KEY = 'vibe.session'

export interface SessionUser {
  id: string
  username: string
  display_name: string
  first_name: string | null
  last_name: string | null
  email: string | null
  avatar_file_id: string | null
  is_bot: boolean
  is_platform_admin: boolean
  time_display: string
  timezone: string | null
}

interface Tokens {
  access_token: string
  refresh_token: string
  expires_in: number
}

interface SessionState {
  accessToken?: string
  refreshToken?: string
  user: SessionUser | null
  login: (username: string, password: string) => Promise<void>
  loginPhone: (verificationId: string) => Promise<void>
  refresh: () => Promise<void>
  refreshSingle: () => Promise<void>
  logout: () => Promise<void>
  clear: () => void
}

function loadPersisted(): Partial<SessionState> {
  try {
    const raw = sessionStorage.getItem(KEY)
    return raw ? (JSON.parse(raw) as Partial<SessionState>) : {}
  } catch {
    return {}
  }
}

function persist(s: SessionState): void {
  const { accessToken, refreshToken, user } = s
  try {
    if (accessToken && refreshToken) {
      sessionStorage.setItem(KEY, JSON.stringify({ accessToken, refreshToken, user }))
    } else {
      sessionStorage.removeItem(KEY)
    }
  } catch {
    /* private mode и т.п. — сессия просто не переживёт перезагрузку */
  }
}

/** Single-flight refresh: параллельные 401-запросы ждут один refresh. */
let refreshing: Promise<void> | null = null

export const useSession = create<SessionState>((set, get) => ({
  user: null,
  ...loadPersisted(),

  login: async (username, password) => {
    const body = await authRequest<Tokens & { user?: SessionUser }>('/auth/login', {
      username: username.trim(),
      password,
    })
    set({ accessToken: body.access_token, refreshToken: body.refresh_token, user: body.user ?? null })
    persist(get())
  },

  /** Вход по номеру (§21.3): POST /auth/phone/complete (verified-верификация). */
  loginPhone: async (verificationId) => {
    const body = await authRequest<Tokens & { user?: SessionUser }>('/auth/phone/complete', {
      verification_id: verificationId,
    })
    set({ accessToken: body.access_token, refreshToken: body.refresh_token, user: body.user ?? null })
    persist(get())
  },

  refresh: async () => {
    const rt = get().refreshToken
    if (!rt) throw new Error('no refresh token')
    const tokens = await authRequest<Tokens>('/auth/refresh', { refresh_token: rt })
    set({ accessToken: tokens.access_token, refreshToken: tokens.refresh_token })
    persist(get())
  },

  /** С single-flight'ом для API-клиента (параллельные 401 → один refresh). */
  refreshSingle: async () => {
    if (!refreshing) {
      refreshing = get()
        .refresh()
        .finally(() => {
          refreshing = null
        })
    }
    await refreshing
  },

  logout: async () => {
    const rt = get().refreshToken
    get().clear()
    if (rt) {
      try {
        await authRequest('/auth/logout', { refresh_token: rt })
      } catch {
        /* best-effort: сессия на клиенте уже чиста */
      }
    }
  },

  clear: () => {
    set({ accessToken: undefined, refreshToken: undefined, user: null })
    persist({} as SessionState)
  },
}))

/** Токен для API/WS вне React. */
export function getAccessToken(): string | undefined {
  return useSession.getState().accessToken
}

async function authRequest<T>(path: string, body: unknown): Promise<T> {
  const base = new URL(import.meta.env.BASE_URL, window.location.origin).pathname.replace(/\/$/, '')
  const resp = await fetch(base + '/api/v1' + path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Vibe-Join': getJoinCode() },
    body: JSON.stringify(body),
  })
  const data = (await resp.json().catch(() => ({}))) as { detail?: string }
  if (!resp.ok) {
    const err = new Error(data.detail ?? 'unauthorized') as Error & { status: number }
    err.status = resp.status
    throw err
  }
  return data as T
}

/** Осталось ли жить access-токен (с запасом 30 с). exp — из payload без подписи. */
export function tokenIsFresh(): boolean {
  const token = getAccessToken()
  if (!token) return false
  try {
    const payload = JSON.parse(atob(token.split('.')[1] ?? '')) as { exp?: number }
    return (payload.exp ?? 0) - 30 > Date.now() / 1000
  } catch {
    return false
  }
}

/** При старте: токен истёк, но refresh есть → тихо обновить. Провал → clear. */
export async function ensureFreshSession(): Promise<boolean> {
  const s = useSession.getState()
  if (!s.refreshToken) {
    s.clear()
    return false
  }
  if (tokenIsFresh()) return true
  try {
    await s.refreshSingle()
    return true
  } catch {
    s.clear()
    return false
  }
}
