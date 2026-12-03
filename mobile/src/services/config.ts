/**
 * Конфигурация приложения (Docs/android.md §3.13, концепция §19): единственная
 * точка доступа к параметрам окружения. Источник — профиль сервера (MMKV,
 * `server-profile.ts`), полученный из GET /server/info при онбординге. Статических
 * `EXPO_PUBLIC_*` больше нет, кроме dev-override'а LiveKit (§3.12).
 *
 * Все адреса выводятся из адреса сервера: REST `{base}/api/v1`, WS `{base}/api/v1/ws`
 * (схема ws/wss по протоколу). Client id мобильного (`kcClientId: "mobile"`) —
 * только историческая пометка в хранилище токенов (§21.4: KC невидим, вход через
 * auth-брокер бэкенда).
 *
 * Геттеры бросают, если профиль не выбран, — все потребители должны жить ПОСЛЕ
 * онбординга (роутинг это гарантирует: без профиля рендерится только connect).
 */

import { wsSchemeFor, useServerProfile } from "./server-profile";

function requireProfile() {
  const profile = useServerProfile.getState().profile;
  if (!profile) {
    throw new Error("Сервер не выбран: конфиг доступен только после онбординга");
  }
  return profile;
}

/** dev-only override LiveKit (§3.12): в dev ws://10.0.2.2:7880, из эмулятора
 * localhost не резолвится.
 *
 * Применяется ТОЛЬКО когда подключённый сервер — dev-адрес (10.0.2.2/localhost).
 * Гейт по профилю, а не по `__DEV__`: EXPO_PUBLIC_* инлайнятся в бандл при сборке
 * (§4 mobile-release), и .env с dev-значением, лежавший рядом при release-сборке,
 * уезжает в релиз — раньше override безусловно перебивал ws_url из room-токена,
 * и телефон на любом реальном сервере коннектился к ws://10.0.2.2:7880
 * («Медиа-сервер недоступен», инцидент 2026-12-01). */
const DEV_HOSTS = new Set(["localhost", "127.0.0.1", "10.0.2.2"]);

function livekitDevOverride(): string | null {
  const override = process.env.EXPO_PUBLIC_LIVEKIT_URL;
  if (!override) return null;
  let host = "";
  try {
    host = new URL(requireProfile().baseUrl).hostname;
  } catch {
    return null; // профиля ещё нет — звонков не бывает, override не нужен
  }
  return DEV_HOSTS.has(host) ? override : null;
}

export const config = {
  /** REST base: {адрес сервера}/api/v1 */
  get apiBase(): string {
    return `${requireProfile().baseUrl}/api/v1`;
  },

  /** WS base: та же точка монтирования, схема ws/wss по протоколу адреса */
  get wsBase(): string {
    const p = requireProfile();
    return `${wsSchemeFor(p.baseUrl)}${p.baseUrl.replace(/^https?:\/\//i, "")}/api/v1/ws`;
  },

  /** @deprecated §21.4 — KC невидим; поле осталось для совместимости профиля. */
  get kcUrl(): string {
    return requireProfile().kcUrl;
  },

  /** @deprecated §21.4 — см. kcUrl. */
  get kcRealm(): string {
    return requireProfile().realm;
  },

  /** client id мобильного клиента — константа продукта (§19.2) */
  kcClientId: "mobile",

  /** Кодовое слово сервера (заголовок X-Vibe-Join); пусто = не задан (§19.5) */
  get joinCode(): string | null {
    const code = requireProfile().joinCode;
    return code ? code : null;
  },

  /** Пуш-конфигурация сервера (§19.6): наличие пушей определяет сервер, не сборка */
  get push() {
    return requireProfile().push;
  },

  /** Ссылка на раздачу APK этого сервера (§3.8/§19.4); не задана — null */
  get appDownloadUrl(): string | null {
    return requireProfile().appDownloadUrl || null;
  },

  /** LiveKit WS для звонков: override — только для dev-сервера, иначе ws_url
   * из room-токена (сервер знает свой публичный LiveKit, §3.12/§3.13) */
  get livekitUrl(): string | null {
    return livekitDevOverride();
  },

  /** OAuth endpoints Keycloak (ROPC — token, PKCE fallback — authorize) */
  /** @deprecated §21.4 — KC-token endpoint из клиента больше не вызывается. */
  get kc() {
    const base = `${this.kcUrl}/realms/${this.kcRealm}`;
    return {
      tokenEndpoint: `${base}/protocol/openid-connect/token`,
      authorizeEndpoint: `${base}/protocol/openid-connect/auth`,
      logoutEndpoint: `${base}/protocol/openid-connect/logout`,
      revocationEndpoint: `${base}/protocol/openid-connect/revoke`,
    };
  },
};
