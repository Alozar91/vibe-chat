/**
 * Keycloak token endpoint — ROPC (основной флоу) + refresh + PKCE-fallback
 * (Docs/android.md §3.2). Формат form-urlencoded, как у любого OAuth2 token endpoint.
 */

import * as Crypto from "expo-crypto";
import { config } from "./config";

export interface TokenResponse {
  access_token: string;
  refresh_token?: string;
  expires_in: number;
  refresh_expires_in?: number;
  token_type: string;
}

export class AuthError extends Error {
  constructor(
    public error: string,
    public errorDescription: string,
    public status: number
  ) {
    super(`${error}: ${errorDescription}`);
  }
}

async function tokenRequest(body: Record<string, string>): Promise<TokenResponse> {
  let response: Response;
  try {
    response = await fetch(config.kc.tokenEndpoint, {
      method: "POST",
      headers: {
        "Content-Type": "application/x-www-form-urlencoded",
        Accept: "application/json",
      },
      body: new URLSearchParams(body).toString(),
    });
  } catch {
    throw new AuthError("network_error", "Keycloak недоступен", 0);
  }

  const data = (await response.json().catch(() => ({}))) as {
    error?: string;
    error_description?: string;
    access_token?: string;
    refresh_token?: string;
    expires_in?: number;
    refresh_expires_in?: number;
    token_type?: string;
  };

  if (!response.ok || !data.access_token) {
    throw new AuthError(
      data.error ?? "unknown_error",
      data.error_description ?? `HTTP ${response.status}`,
      response.status
    );
  }

  return {
    access_token: data.access_token,
    refresh_token: data.refresh_token,
    expires_in: data.expires_in ?? 300,
    refresh_expires_in: data.refresh_expires_in,
    token_type: data.token_type ?? "Bearer",
  };
}

/** ROPC: пароль проходит только через нативную форму в KC token endpoint (§3.2). */
export function ropcLogin(username: string, password: string): Promise<TokenResponse> {
  return tokenRequest({
    grant_type: "password",
    client_id: config.kcClientId,
    scope: "openid profile email",
    username,
    password,
  });
}

/** Refresh flow: обмен refresh-токена на новую пару. Клиент обязан совпадать
 * с выдавшим токены (§20.7): refresh от чужого client_id = invalid_grant. */
export function refreshToken(refresh_token: string, clientId?: string): Promise<TokenResponse> {
  return tokenRequest({
    grant_type: "refresh_token",
    client_id: clientId ?? config.kcClientId,
    refresh_token,
  });
}

/** Revoke refresh-токена (logout, §3.2): ошибка не фатальна — локальная очистка всё равно идёт.
 * Клиент обязателен тот же, что выдал токен (invalid_client в противном случае). */
export async function revokeToken(token: string, clientId?: string): Promise<void> {
  try {
    await fetch(config.kc.revocationEndpoint ?? `${config.kcUrl}/realms/${config.kcRealm}/protocol/openid-connect/revoke`, {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({
        client_id: clientId ?? config.kcClientId,
        token,
      }).toString(),
    });
  } catch {
  }
}

// ── Вход по номеру телефона (§20.7, web-аналог §20.2) ─────────────────────
// KC-клиент mobile-phone (PKCE, redirect vibechat://callback, override флоу
// phone-browser — тот же, что у web'а): SPI звонит абоненту, после вебхука
// отдаёт код. Токены этого клиента — полноценная сессия (default-scope
// backend-api как у mobile), отдельный ROPC-шаг не нужен: у аккаунта,
// найденного по номеру, пароль есть, но клиенту он не требуется.

const PHONE_KC_CLIENT_ID = "mobile-phone";

function phoneKcEndpoints() {
  const base = `${config.kcUrl}/realms/${config.kcRealm}`;
  return {
    authorize: `${base}/protocol/openid-connect/auth`,
  };
}

/** PKCE-сессия входа по номеру (клиент mobile-phone). */
export interface PhoneLoginSession {
  session: PkceSession;
  loginHint?: string;
}

/** Создать PKCE-сессию входа по номеру (отдельно от флоу основного клиента). */
export async function createPhoneLoginSession(loginHint?: string): Promise<PhoneLoginSession> {
  return { session: await createPkceSession(), loginHint };
}

/** authorize-URL входа по номеру: mobile-phone + login_hint (автостарт SPI). */
export function buildPhoneAuthorizeUrl(flow: PhoneLoginSession): string {
  const params = new URLSearchParams({
    client_id: PHONE_KC_CLIENT_ID,
    response_type: "code",
    scope: "openid",
    redirect_uri: "vibechat://callback",
    code_challenge: flow.session.challenge,
    code_challenge_method: "S256",
    state: flow.session.state,
  });
  if (flow.loginHint) params.set("login_hint", flow.loginHint);
  return `${phoneKcEndpoints().authorize}?${params.toString()}`;
}

// ── PKCE-fallback (§3.2): если ROPC недоступен — Custom Tab ────────────────

const PKCE_CHARSET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~";

function randomPkceString(length: number): string {
  const bytes = Crypto.getRandomBytes(length);
  let result = "";
  for (let i = 0; i < length; i++) {
    result += PKCE_CHARSET[bytes[i] % PKCE_CHARSET.length];
  }
  return result;
}

/** S256: BASE64URL(SHA256(verifier)) без паддинга. */
async function s256Challenge(verifier: string): Promise<string> {
  const digest = await Crypto.digestStringAsync(
    Crypto.CryptoDigestAlgorithm.SHA256,
    verifier,
    { encoding: Crypto.CryptoEncoding.BASE64 }
  );
  // BASE64 → BASE64URL и срез паддинга (RFC 7636)
  return digest.replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export interface PkceSession {
  verifier: string;
  challenge: string;
  state: string;
}

/** Подготовка PKCE-параметров (вызывается до открытия Custom Tab). */
export async function createPkceSession(): Promise<PkceSession> {
  const verifier = randomPkceString(64);
  const challenge = await s256Challenge(verifier);
  const state = randomPkceString(16);
  return { verifier, challenge, state };
}

/** URL authorize-запроса для Custom Tab (KC выдаёт refresh и без offline_access). */
export function buildAuthorizeUrl(session: PkceSession): string {
  const params = new URLSearchParams({
    client_id: config.kcClientId,
    response_type: "code",
    scope: "openid profile email",
    redirect_uri: "vibechat://callback",
    code_challenge: session.challenge,
    code_challenge_method: "S256",
    state: session.state,
  });
  return `${config.kc.authorizeEndpoint}?${params.toString()}`;
}

/** Обмен кода на токены (redirect попал в app по vibechat://callback).
 * clientId — чей код (основной mobile или phone-клиент mobile-phone, §20.7). */
export function exchangePkceCode(code: string, verifier: string, clientId: string = config.kcClientId): Promise<TokenResponse> {
  return tokenRequest({
    grant_type: "authorization_code",
    client_id: clientId,
    redirect_uri: "vibechat://callback",
    code,
    code_verifier: verifier,
  });
}

// ── Auth-брокер (§21): вход/refresh/logout через БЭКЕНД — KC невидим ───────
// Единственный путь парольного входа: POST /auth/login|refresh|logout.
// X-Vibe-Join добавляет api-client; здесь — свой fetch (нет ещё токена сессии).

const JOIN_HEADER = (): Record<string, string> =>
  config.joinCode ? { "X-Vibe-Join": config.joinCode } : {};

function brokerError(status: number, detail: string): AuthError {
  const known: Record<string, string> = {
    invalid_credentials: "Неверный логин или пароль",
    account_not_set_up: "Аккаунт не активирован — завершите настройку учётной записи",
    account_disabled: "Аккаунт отключён",
    join_code_required: "Неверное кодовое слово сервера",
  };
  if (status === 429) return new AuthError("rate_limited", "Слишком много попыток — подождите минуту", 429);
  if (status === 502) return new AuthError("kc_unavailable", "Сервис аутентификации недоступен, попробуйте позже", 502);
  if (status === 503) return new AuthError("broker_not_configured", "Вход не настроен на сервере", 503);
  return new AuthError(detail || "unknown_error", known[detail] ?? `Ошибка входа (${status})`, status);
}

async function brokerRequest(path: string, body: Record<string, string>): Promise<TokenResponse> {
  let response: Response;
  try {
    response = await fetch(`${config.apiBase}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json", ...JOIN_HEADER() },
      body: JSON.stringify(body),
    });
  } catch {
    throw new AuthError("network_error", "Сервер недоступен", 0);
  }
  const data = (await response.json().catch(() => ({}))) as {
    detail?: string;
    access_token?: string;
    refresh_token?: string;
    expires_in?: number;
    token_type?: string;
  };
  if (!response.ok || !data.access_token) {
    // /auth/logout отвечает 204 — валидный случай без тела
    if (response.ok) {
      return { access_token: "", refresh_token: "", expires_in: 0, token_type: "Bearer" };
    }
    throw brokerError(response.status, data.detail ?? "");
  }
  return {
    access_token: data.access_token,
    refresh_token: data.refresh_token,
    expires_in: data.expires_in ?? 300,
    token_type: data.token_type ?? "Bearer",
  };
}

/** Вход (§21): POST /auth/login — ROPC выполняет бэкенд, клиент не видит KC. */
export function brokerLogin(username: string, password: string): Promise<TokenResponse> {
  return brokerRequest("/auth/login", { username, password });
}

/** Обновление пары (§21): POST /auth/refresh через бэкенд. */
export function brokerRefresh(refresh_token: string): Promise<TokenResponse> {
  return brokerRequest("/auth/refresh", { refresh_token });
}

/** Revoke refresh-токена (§21): POST /auth/logout. Ошибка не фатальна. */
export async function brokerLogout(refresh_token: string): Promise<void> {
  try {
    await fetch(`${config.apiBase}/auth/logout`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...JOIN_HEADER() },
      body: JSON.stringify({ refresh_token }),
    });
  } catch {
    // best-effort: локальная очистка всё равно идёт
  }
}
