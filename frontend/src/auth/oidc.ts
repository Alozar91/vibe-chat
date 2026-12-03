/** Остатки OIDC-механики (§21 W2): только вход по телефону (§20) до этапа W5 —
 * authorize редирект через KC-клиент frontend-phone. Парольный вход —
 * через auth-брокер (src/auth/session.ts), KC для него невидим.
 */

import { UserManager } from 'oidc-client-ts'

const KC_URL = import.meta.env.VITE_KC_URL ?? 'http://localhost:8080'
const REALM = import.meta.env.VITE_KC_REALM ?? 'vibe-chat'

// base-aware (§13): при деплое под подпуть redirect возвращается на <origin>/<base>/login
export const APP_BASE = import.meta.env.BASE_URL.replace(/\/$/, '')

/** Токен для API-клиента вне React: прокидывается из AuthGate через setTokenGetter. */
let tokenGetter: () => string | undefined = () => undefined

export function setTokenGetter(get: () => string | undefined): void {
  tokenGetter = get
}

export function getAccessToken(): string | undefined {
  return tokenGetter()
}

/** Вход по номеру телефона (§20): authorize через отдельный KC-клиент
 * frontend-phone (PKCE, тот же redirect-хост). Код этого клиента SPA не
 * обменивает — колбэк-страница сразу перезапускает обычный вход основного
 * клиента (KC-сессия уже установлена звонком, auth-cookie проходит мгновенно).
 * После W5 (§21.3) этот редирект заменится брокерским флоу.
 */
export function signinPhoneRedirect(loginHint?: string): void {
  void mgrRedirect('frontend-phone', 'phone-callback', loginHint || undefined)
}

/** Перезапуск обычного входа (клиент frontend) после phone-callback (§20). */
export function startMainSignin(): void {
  void mgrRedirect('frontend', 'login', undefined)
}

function mgrRedirect(clientId: string, callbackPage: string, loginHint?: string): Promise<void> {
  const mgr = new UserManager({
    authority: `${KC_URL}/realms/${REALM}`,
    client_id: clientId,
    redirect_uri: window.location.origin + APP_BASE + '/' + callbackPage,
    response_type: 'code',
    scope: 'openid',
  })
  return mgr.signinRedirect({ login_hint: loginHint })
}
