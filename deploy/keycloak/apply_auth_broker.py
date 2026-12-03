#!/usr/bin/env python3
"""Применение auth-брокера (§21) к живому realm'у Keycloak.

`--import-realm` не обновляет уже существующий realm, поэтому на действующем
стенде клиент `backend-auth` донастраивается этим скриптом через Admin API.
Для чистой установки ничего не нужно — всё уже в realm-export.json.

Запуск на стенде (host-порт KC — 127.0.0.1:8081):

    cd /root/vibe-chat/deploy
    set -a; . ./server.env; set +a   # KC_BACKEND_ADMIN_SECRET, KC_AUTH_CLIENT_SECRET
    /root/vibe-chat/backend/.venv/bin/python keycloak/apply_auth_broker.py

Env:
    KC_BASE                default http://127.0.0.1:8081
    KC_REALM               default vibe-chat
    KC_BACKEND_ADMIN_SECRET — секрет клиента backend-admin (client_credentials)
    KC_AUTH_CLIENT_SECRET  — секрет нового клиента backend-auth
"""

from __future__ import annotations

import os
import sys
import urllib.parse

import httpx

KC_BASE = os.environ.get("KC_BASE", "http://127.0.0.1:8081").rstrip("/")
REALM = os.environ.get("KC_REALM", "vibe-chat")
ADMIN_SECRET = os.environ.get("KC_BACKEND_ADMIN_SECRET", "")
AUTH_SECRET = os.environ.get("KC_AUTH_CLIENT_SECRET", "")

CLIENT_ID = "backend-auth"
LEGACY_CLIENTS = ["frontend", "mobile", "frontend-phone", "mobile-phone"]
PHONE_CLIENT_ID = "backend-phone"
DIRECT_FLOW = "phone-direct"
DEFAULT_SCOPES = ["basic", "profile", "email", "roles", "web-origins", "backend-api"]

CHANGES: list[str] = []


def api(client: httpx.Client, method: str, path: str, **kwargs: object) -> httpx.Response:
    base = f"{KC_BASE}/admin/realms/{urllib.parse.quote(REALM)}"
    r = client.request(method, f"{base}{path}", **kwargs)  # type: ignore[arg-type]
    if r.status_code >= 300:
        print(f"ERROR {method} {path}: {r.status_code} {r.text[:500]}")
        sys.exit(1)
    return r


def main() -> None:
    if not ADMIN_SECRET:
        sys.exit("KC_BACKEND_ADMIN_SECRET not set")
    if not AUTH_SECRET:
        sys.exit("KC_AUTH_CLIENT_SECRET not set")

    with httpx.Client(timeout=30) as c:
        r = c.post(
            f"{KC_BASE}/realms/{REALM}/protocol/openid-connect/token",
            data={
                "grant_type": "client_credentials",
                "client_id": "backend-admin",
                "client_secret": ADMIN_SECRET,
            },
        )
        if r.status_code != 200:
            sys.exit(f"admin token failed: {r.status_code} {r.text[:300]}")
        c.headers["Authorization"] = f"Bearer {r.json()['access_token']}"

        # Проверяем smoke'ом ROPC возможность клиента: сначала сам клиент
        clients = api(c, "GET", "/clients?clientId=" + CLIENT_ID).json()
        if clients:
            cl = clients[0]
            changed = []
            if not cl.get("directAccessGrantsEnabled"):
                cl["directAccessGrantsEnabled"] = True
                changed.append("directAccessGrantsEnabled=true")
            if "backend-api" not in (cl.get("defaultClientScopes") or []):
                cl["defaultClientScopes"] = list(cl.get("defaultClientScopes") or []) + ["backend-api"]
                changed.append("defaultClientScopes+=backend-api")
            if changed:
                api(c, "PUT", f"/clients/{cl['id']}", json=cl)
                CHANGES.append(f"client {CLIENT_ID}: " + ", ".join(changed))
            else:
                print(f"client {CLIENT_ID}: ok")
        else:
            api(c, "POST", "/clients", json={
                "clientId": CLIENT_ID,
                "name": "Vibe Chat Auth Broker (§21)",
                "enabled": True,
                "protocol": "openid-connect",
                "publicClient": False,
                "standardFlowEnabled": False,
                "directAccessGrantsEnabled": True,
                "serviceAccountsEnabled": False,
                "secret": AUTH_SECRET,
                "defaultClientScopes": DEFAULT_SCOPES,
                "optionalClientScopes": [],
                "webOrigins": [],
                "redirectUris": [],
            })
            CHANGES.append(f"client {CLIENT_ID}: created")

        # Секрет: в KC 26.8 GET/POST — /clients/{id}/client-secret (POST только
        # ре-генерирует и игнорирует value), установка — PUT клиента с полем secret
        cl = api(c, "GET", "/clients?clientId=" + CLIENT_ID).json()[0]
        cl_full = api(c, "GET", f"/clients/{cl['id']}").json()
        if cl_full.get("secret") != AUTH_SECRET:
            cl_full["secret"] = AUTH_SECRET
            api(c, "PUT", f"/clients/{cl['id']}", json=cl_full)
            CHANGES.append(f"client {CLIENT_ID}: secret set")
        else:
            print(f"client {CLIENT_ID}: secret ok")

        # Smoke: ROPC конфиденциальным клиентом на несуществующем юзере должен
        # дать 401 invalid_grant (а не invalid_client — иначе direct grants off)
        r = c.post(
            f"{KC_BASE}/realms/{REALM}/protocol/openid-connect/token",
            data={
                "grant_type": "password",
                "client_id": CLIENT_ID,
                "client_secret": AUTH_SECRET,
                "username": "smoke-nonexistent-user",
                "password": "wrong",
                "scope": "openid",
            },
        )
        if r.status_code == 400 and "invalid_grant" in r.text:
            print("smoke ROPC: client accepts direct grant (400 invalid_grant for fake user)")
        else:
            sys.exit(f"smoke ROPC failed: {r.status_code} {r.text[:300]}")

        # ── Телефонный вход (§21.3): клиент backend-phone + direct-grant флоу ──

        clients = api(c, "GET", "/clients?clientId=" + PHONE_CLIENT_ID).json()
        if clients:
            cl = clients[0]
            changed = []
            if not cl.get("directAccessGrantsEnabled"):
                cl["directAccessGrantsEnabled"] = True
                changed.append("directAccessGrantsEnabled=true")
            if "backend-api" not in (cl.get("defaultClientScopes") or []):
                cl["defaultClientScopes"] = list(cl.get("defaultClientScopes") or []) + ["backend-api"]
                changed.append("defaultClientScopes+=backend-api")
            if changed:
                api(c, "PUT", f"/clients/{cl['id']}", json=cl)
                CHANGES.append(f"client {PHONE_CLIENT_ID}: " + ", ".join(changed))
            else:
                print(f"client {PHONE_CLIENT_ID}: ok")
        else:
            api(c, "POST", "/clients", json={
                "clientId": PHONE_CLIENT_ID,
                "name": "Vibe Chat Phone Auth Broker (§21.3)",
                "enabled": True,
                "protocol": "openid-connect",
                "publicClient": False,
                "standardFlowEnabled": False,
                "directAccessGrantsEnabled": True,
                "serviceAccountsEnabled": False,
                "secret": AUTH_SECRET,
                "defaultClientScopes": DEFAULT_SCOPES,
                "optionalClientScopes": [],
                "webOrigins": [],
                "redirectUris": [],
            })
            CHANGES.append(f"client {PHONE_CLIENT_ID}: created")

        # Флоу phone-direct: исполнение phone-direct-auth (REQUIRED)
        flows = api(c, "GET", "/authentication/flows").json()
        flow = next((f for f in flows if f.get("alias") == DIRECT_FLOW), None)
        if flow is None:
            api(c, "POST", "/authentication/flows", json={
                "alias": DIRECT_FLOW,
                "description": "Телефонный вход §21.3: OTP из /auth/phone/complete, SPI consumes",
                "providerId": "basic-flow",
                "topLevel": True,
                "builtIn": False,
            })
            CHANGES.append(f"flow {DIRECT_FLOW}: created")
            flows = api(c, "GET", "/authentication/flows").json()
            flow = next(f for f in flows if f.get("alias") == DIRECT_FLOW)
        else:
            print(f"flow {DIRECT_FLOW}: exists (id={flow['id']})")

        execs = api(c, "GET", f"/authentication/flows/{DIRECT_FLOW}/executions").json()
        spi_exec = next((e for e in execs if e.get("providerId") == "phone-direct-auth"), None)
        if spi_exec is None:
            # KC 26.8: POST /authentication/executions принимает ПОЛНЫЙ representation
            # с parentFlow (форма {"provider": ...} из старых версий отвергается);
            # провайдер должен быть загружен (см. META-INF/services в jar)
            api(c, "POST", "/authentication/executions", json={
                "authenticator": "phone-direct-auth",
                "authenticatorFlow": False,
                "requirement": "REQUIRED",
                "priority": 10,
                "parentFlow": flow["id"],
            })
            execs = api(c, "GET", f"/authentication/flows/{DIRECT_FLOW}/executions").json()
            spi_exec = next((e for e in execs if e.get("providerId") == "phone-direct-auth"), None)
            if spi_exec is None:
                sys.exit("execution phone-direct-auth: creation failed")
            CHANGES.append("execution phone-direct-auth: added")
        if spi_exec and spi_exec.get("requirement") != "REQUIRED":
            api(c, "PUT", f"/authentication/executions/{spi_exec['id']}", json={
                "requirement": "REQUIRED",
            })
            CHANGES.append("execution phone-direct-auth: REQUIRED")

        # Конфиг execution'а: URL сервиса верификации + API-key (как у browser-SPI)
        verify_url = os.environ.get("VERIFY_SERVICE_URL", "http://backend:8000")
        api_key = os.environ.get("PHONE_VERIFY_API_KEY", "")
        if spi_exec:
            detail = api(c, "GET", f"/authentication/executions/{spi_exec['id']}").json()
            cfg_uuid = detail.get("authenticatorConfig")
            current = api(c, "GET", f"/authentication/config/{cfg_uuid}").json() if cfg_uuid else None
            if current and (current.get("config") or {}).get("serviceApiKey") == api_key:
                print("execution phone-direct-auth: config ok")
            elif api_key:
                api(c, "POST", f"/authentication/executions/{spi_exec['id']}/config", json={
                    "alias": "vibe-phone-direct",
                    "config": {"verificationServiceUrl": verify_url, "serviceApiKey": api_key},
                })
                CHANGES.append("execution phone-direct-auth: config set")

        # Привязка directGrant-флоу к клиенту backend-phone (PUT резолвит по ID).
        # ВАЖНО (KC 26.8): ключ в binding overrides — «direct_grant» (с подчёркиванием);
        # «directGrant» молча игнорируется, работает встроенный флоу пароля.
        cl = api(c, "GET", "/clients?clientId=" + PHONE_CLIENT_ID).json()[0]
        cl_full = api(c, "GET", f"/clients/{cl['id']}").json()
        bindings = cl_full.get("authenticationFlowBindingOverrides") or {}
        if bindings.get("direct_grant") != flow["id"] or "directGrant" in bindings:
            cl_full["authenticationFlowBindingOverrides"] = {"direct_grant": flow["id"]}
            api(c, "PUT", f"/clients/{cl['id']}", json=cl_full)
            CHANGES.append(f"client {PHONE_CLIENT_ID}: bindings -> direct_grant only")
        cl = api(c, "GET", "/clients?clientId=" + PHONE_CLIENT_ID).json()[0]
        if cl.get("authenticationFlowBindingOverrides", {}).get("direct_grant") != flow["id"]:
            cl_full = api(c, "GET", f"/clients/{cl['id']}").json()
            cl_full["authenticationFlowBindingOverrides"] = {"direct_grant": flow["id"]}
            api(c, "PUT", f"/clients/{cl['id']}", json=cl_full)
            CHANGES.append(f"client {PHONE_CLIENT_ID}: direct_grant flow bound")
        else:
            print(f"client {PHONE_CLIENT_ID}: flow bound ok")

        # ── W6 (§21.4): публичные клиенты больше не используются — выключены.
        # Токены/сессии старых приложений перестают обновляться — обновление
        # через гейт min_version (ссылка на APK в блокирующем экране и баннере).
        for cid in LEGACY_CLIENTS:
            lc = api(c, "GET", "/clients?clientId=" + cid).json()
            if lc and lc[0].get("enabled"):
                lc[0]["enabled"] = False
                api(c, "PUT", f"/clients/{lc[0]['id']}", json=lc[0])
                CHANGES.append(f"client {cid}: disabled (§21.4)")
            elif lc:
                print(f"client {cid}: already disabled")

    if CHANGES:
        print("APPLIED:")
        for ch in CHANGES:
            print(" -", ch)
    else:
        print("nothing to change — realm already configured")


if __name__ == "__main__":
    main()
