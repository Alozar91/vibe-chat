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

    if CHANGES:
        print("APPLIED:")
        for ch in CHANGES:
            print(" -", ch)
    else:
        print("nothing to change — realm already configured")


if __name__ == "__main__":
    main()
