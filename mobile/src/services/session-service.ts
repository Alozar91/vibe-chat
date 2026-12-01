/**
 * Session orchestration (Docs/android.md §3.2): login/restore/logout как
 * сервис, не UI. UI только вызывает и рендерит результат.
 *
 * Жизненный цикл:
 *   холодный старт: tokens → refresh → /users/me → authenticated
 *   login: ROPC → tokens → /users/me
 *   logout: revoke refresh → очистка (WS/пуши придут на этапах 4/6)
 */

import { useSession, type SessionUser } from "../stores/session";
import { api } from "./api-client";
import {
  ropcLogin,
  refreshToken,
  revokeToken,
  exchangePkceCode,
  buildAuthorizeUrl,
  buildPhoneAuthorizeUrl,
  createPkceSession,
  createPhoneLoginSession,
  AuthError,
  type PkceSession,
  type PhoneLoginSession,
} from "./kc-auth";
import { config } from "./config";
import { clearTokens, loadTokens, saveTokens } from "./token-storage";
import { clearCacheStorage } from "./offline-cache";
import {
  ensureNotificationChannel,
  registerPushToken,
  requestNotificationPermission,
  unregisterPushToken,
} from "./push-service";
import type { TokenResponse } from "./kc-auth";

interface UserMe {
  id: string;
  username: string;
  display_name: string;
  phone?: string | null;
}

async function persistTokens(tokens: TokenResponse, kcClientId?: string): Promise<void> {
  await saveTokens({
    access_token: tokens.access_token,
    refresh_token: tokens.refresh_token ?? "",
    access_expires_at: Date.now() + tokens.expires_in * 1000 - 30_000,
    // Клиент, выдавший токены (§20.7): refresh/revoke — только от него
    // (refresh от чужого client_id = invalid_grant → ложный разлогин).
    kc_client_id: kcClientId ?? config.kcClientId,
  });
}

async function fetchMe(accessToken: string): Promise<SessionUser> {
  const me = await api<UserMe>("/users/me", { accessToken });
  return { id: me.id, username: me.username, display_name: me.display_name, phone: me.phone ?? null };
}

/**
 * Пуши после входа (§3.9): разрешение → канал → регистрация токена.
 * Fire-and-forget: отказ/ошибка не мешают работе приложения (без пушей — ок).
 * Разрешение спрашивается один раз (не тревожим повторно, §3.9).
 */
let permissionAsked = false;

async function setupPush(): Promise<void> {
  if (permissionAsked) {
    // диалог уже был (не важно чем кончился) — только перерегистрация токена
    await registerPushToken();
    return;
  }
  permissionAsked = true;
  const granted = await requestNotificationPermission();
  if (!granted) return; // §3.9: отказ — приложение работает без пушей
  await ensureNotificationChannel();
  await registerPushToken();
}

/** ROPC-логин: нативная форма → KC token endpoint → /users/me. */
export async function login(username: string, password: string): Promise<void> {
  let tokens: TokenResponse;
  try {
    tokens = await ropcLogin(username, password);
  } catch (e) {
    // Fallback §3.2: ROPC отключён/недоступен (invalid_grant/403, кроме
    // «неверный логин-пароль» и network_error) → PKCE через Custom Tab.
    if (
      e instanceof AuthError &&
      e.status >= 400 &&
      e.status < 500 &&
      e.error !== "invalid_grant" &&
      e.error !== "network_error"
    ) {
      tokens = await loginViaPkce();
    } else {
      throw e;
    }
  }
  await persistTokens(tokens, config.kcClientId);
  const user = await fetchMe(tokens.access_token);
  useSession.getState().setUser(user);
  useSession.getState().setAuthenticated(true);
  void setupPush();
}

// ── PKCE-fallback (§3.2): Custom Tab → vibechat://callback → обмен кода ────
// sessionStorage для verifier/state — не Keystore (краткоживущие, только на
// время флоу); глубже UI-слоя не идём: openAuthSessionAsync открывает Chrome
// Custom Tab и ждёт redirect на vibechat://callback.
// Два клиента на одном redirect_uri (§20.7): основной mobile (fallback) и
// mobile-phone (вход по номеру) — различаем по state, обмен — своим client_id.

interface PendingPkce {
  session: PkceSession;
  clientId: string;
  resolve: (tokens: TokenResponse) => void;
  reject: (e: unknown) => void;
}

let pendingPkce: PendingPkce | null = null;

/** Завершение PKCE-флоу: вызывается из deep link (app/_layout.tsx). */
export async function handlePkceRedirect(url: string): Promise<void> {
  if (!pendingPkce) return;
  const pending = pendingPkce;
  pendingPkce = null;
  try {
    const params = new URL(url).searchParams;
    const error = params.get("error");
    if (error) {
      throw new AuthError(error, params.get("error_description") ?? "PKCE failed", 400);
    }
    const code = params.get("code");
    const state = params.get("state");
    if (!code) throw new AuthError("invalid_request", "Нет code в redirect", 400);
    if (state !== pending.session.state) {
      throw new AuthError("invalid_grant", "state mismatch (CSRF)", 400);
    }
    const tokens = await exchangePkceCode(code, pending.session.verifier, pending.clientId);
    pending.resolve(tokens);
  } catch (e) {
    pending.reject(e);
  }
}

function pkceLogin(authorizeUrl: string, session: PkceSession, clientId: string): Promise<TokenResponse> {
  // expo-web-browser импорт ленивый: модуль тяжёлый, в основном флоу (ROPC) не нужен
  // eslint-disable-next-line @typescript-eslint/no-var-requires
  const { openAuthSessionAsync } = require("expo-web-browser");
  return new Promise<TokenResponse>((resolve, reject) => {
    pendingPkce = { session, clientId, resolve, reject };
    openAuthSessionAsync(authorizeUrl, "vibechat://callback")
      .then((result: { type: string; url?: string }) => {
        if (result.type !== "success" || !result.url) {
          if (pendingPkce?.session.state === session.state) pendingPkce = null;
          reject(new AuthError("pkce_cancelled", "Вход через браузер отменён", 0));
          return;
        }
        void handlePkceRedirect(result.url);
      })
      .catch((e: unknown) => {
        if (pendingPkce?.session.state === session.state) pendingPkce = null;
        reject(e);
      });
  });
}

function loginViaPkce(): Promise<TokenResponse> {
  return createPkceSession().then((session) =>
    pkceLogin(buildAuthorizeUrl(session), session, config.kcClientId),
  );
}

/** Вход по номеру телефона (§20.7): mobile-phone + phone-browser флоу.
 * Возвращает ошибку SPI как AuthError (spi_failed и т.п.) — UI показывает. */
export async function loginByPhone(loginHint?: string): Promise<void> {
  const flow: PhoneLoginSession = await createPhoneLoginSession(loginHint);
  let tokens: TokenResponse;
  try {
    tokens = await pkceLogin(buildPhoneAuthorizeUrl(flow), flow.session, PHONE_KC_CLIENT_ID);
  } catch (e) {
    if (e instanceof AuthError && e.error === "pkce_cancelled") {
      throw new AuthError("phone_login_cancelled", "Вход по номеру отменён", 0);
    }
    throw e;
  }
  await persistTokens(tokens, PHONE_KC_CLIENT_ID);
  const user = await fetchMe(tokens.access_token);
  useSession.getState().setUser(user);
  useSession.getState().setAuthenticated(true);
  void setupPush();
}

const PHONE_KC_CLIENT_ID = "mobile-phone";

/** Холодный старт: refresh из Keystore → /users/me. Не бросает — просто разлогинивает. */
export async function restoreSession(): Promise<void> {
  useSession.getState().setRestoring(true);
  try {
    const stored = await loadTokens();
    if (!stored || !stored.refresh_token) {
      useSession.getState().setAuthenticated(false);
      return;
    }
    const tokens = await refreshToken(stored.refresh_token, stored.kc_client_id);
    await persistTokens(tokens, stored.kc_client_id);
    const user = await fetchMe(tokens.access_token);
    useSession.getState().setUser(user);
    useSession.getState().setAuthenticated(true);
    void setupPush();
  } catch {
    await clearTokens();
    useSession.getState().setUser(null);
    useSession.getState().setAuthenticated(false);
  } finally {
    useSession.getState().setRestoring(false);
  }
}

/** Обновление access-токена для api-client (401 → refresh → retry). */
export async function refreshAccessToken(): Promise<string | null> {
  const stored = await loadTokens();
  if (!stored || !stored.refresh_token) return null;
  try {
    const tokens = await refreshToken(stored.refresh_token, stored.kc_client_id);
    await persistTokens(tokens, stored.kc_client_id);
    return tokens.access_token;
  } catch {
    await logoutLocal();
    return null;
  }
}

export async function getAccessToken(): Promise<string | null> {
  const stored = await loadTokens();
  if (!stored) return null;
  if (Date.now() < stored.access_expires_at) return stored.access_token;
  return refreshAccessToken();
}

/** Logout: revoke → отвязка пуш-токена → очистка локального состояния (§3.2, §3.8). */
export async function logout(): Promise<void> {
  const stored = await loadTokens();
  if (stored?.refresh_token) await revokeToken(stored.refresh_token, stored.kc_client_id);
  await unregisterPushToken(); // нужен живой access — до logoutLocal
  await logoutLocal();
}

/** Локальная очистка без revoke (refresh не удался/токенов нет). */
export async function logoutLocal(): Promise<void> {
  await clearTokens();
  clearCacheStorage(); // оффлайн-кэш сообщений/чатов не должен переживать смену пользователя
  useSession.getState().setUser(null);
  useSession.getState().setAuthenticated(false);
}

export { AuthError };
