#!/usr/bin/env python3
"""Применение телефона-авторизации (§20) к живому realm'у Keycloak.

`--import-realm` не обновляет уже существующий realm (§13), поэтому на
действующем стенде клиент/флоу/атрибут профиля донастраиваются этим скриптом
через Admin API. Для чистой установки ничего не нужно — всё уже в
realm-export.json (скрипт безопасно запустить и там: всё найдёт и ничего не меняет).

Запуск на стенде (host-порт KC — 127.0.0.1:8081):

    cd /root/vibe-chat/deploy
    set -a; . ./server.env; set +a   # KC_BACKEND_ADMIN_SECRET, PHONE_VERIFY_API_KEY
    ./.venv/bin/python keycloak/apply_phone_auth.py

Env:
    KC_BASE              default http://127.0.0.1:8081 (внутри докер-сети — http://keycloak:8080)
    KC_REALM             default vibe-chat
    KC_BACKEND_ADMIN_SECRET  — секрет клиента backend-admin (client_credentials)
    PHONE_VERIFY_API_KEY — api-key SPI → бэкенд (идёт в конфиг execution'а)
    VERIFY_SERVICE_URL   default http://backend:8000 (SPI → бэкенд, докер-сеть)
"""

from __future__ import annotations

import os
import sys
import urllib.parse

import httpx

KC_BASE = os.environ.get("KC_BASE", "http://127.0.0.1:8081").rstrip("/")
REALM = os.environ.get("KC_REALM", "vibe-chat")
ADMIN_SECRET = os.environ.get("KC_BACKEND_ADMIN_SECRET", "")
VERIFY_API_KEY = os.environ.get("PHONE_VERIFY_API_KEY", "")
VERIFY_SERVICE_URL = os.environ.get("VERIFY_SERVICE_URL", "http://backend:8000")

CLIENT_ID = "frontend-phone"
FLOW_ALIAS = "phone-browser"
SPI = "phone-call-auth"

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
    if not VERIFY_API_KEY:
        sys.exit("PHONE_VERIFY_API_KEY not set")

    with httpx.Client(timeout=30) as c:
        # Токен Admin API (client_credentials, клиент backend-admin)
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
        token = r.json()["access_token"]
        c.headers["Authorization"] = f"Bearer {token}"

        # 1) Клиент frontend-phone
        clients = api(c, "GET", "/clients?clientId=" + CLIENT_ID).json()
        if clients:
            cl = clients[0]
            if cl.get("authenticationFlowBindingOverrides", {}).get("browser") == FLOW_ALIAS:
                print(f"client {CLIENT_ID}: ok")
            else:
                cl["authenticationFlowBindingOverrides"] = {"browser": FLOW_ALIAS}
                api(c, "PUT", f"/clients/{cl['id']}", json=cl)
                CHANGES.append(f"client {CLIENT_ID}: flow override set")
        else:
            # redirectUris/webOrigins наследуем от клиента frontend
            fe = api(c, "GET", "/clients?clientId=frontend").json()
            fe = fe[0] if fe else {}
            body = {
                "clientId": CLIENT_ID,
                "name": "Vibe Chat SPA — вход по телефону (§20)",
                "enabled": True,
                "protocol": "openid-connect",
                "publicClient": True,
                "standardFlowEnabled": True,
                "directAccessGrantsEnabled": False,
                "redirectUris": fe.get("redirectUris", []),
                "webOrigins": fe.get("webOrigins", []),
                "attributes": {"pkce.code.challenge.method": "S256"},
                "defaultClientScopes": fe.get("defaultClientScopes", ["basic", "profile", "email", "roles", "web-origins", "backend-api"]),
                "optionalClientScopes": [],
                "authenticationFlowBindingOverrides": {"browser": FLOW_ALIAS},
            }
            api(c, "POST", "/clients", json=body)
            CHANGES.append(f"client {CLIENT_ID}: created")

        # 2) Флоу phone-browser
        flows = api(c, "GET", "/authentication/flows").json()
        flow = next((f for f in flows if f.get("alias") == FLOW_ALIAS), None)
        if flow is None:
            api(c, "POST", "/authentication/flows", json={
                "alias": FLOW_ALIAS,
                "description": "Вход по номеру телефона (обратный Flash Call Plusofon, §20)",
                "providerId": "basic-flow",
                "topLevel": True,
                "builtIn": False,
            })
            CHANGES.append(f"flow {FLOW_ALIAS}: created")
        else:
            print(f"flow {FLOW_ALIAS}: exists")

        # 3) Execution'ы флоу: auth-cookie (priority 10) и phone-call-auth (20, с конфигом)
        execs = api(c, "GET", f"/authentication/flows/{FLOW_ALIAS}/executions").json()
        by_provider: dict[str, dict] = {}
        for e in execs:
            p = e.get("providerId")
            if p:
                by_provider[p] = e
        cfg_alias = "vibe-phone"
        if "auth-cookie" not in by_provider:
            api(c, "POST", f"/authentication/executions", json={"provider": "auth-cookie"})
            execs = api(c, "GET", f"/authentication/flows/{FLOW_ALIAS}/executions").json()
            by_provider = {e.get("providerId"): e for e in execs if e.get("providerId")}
            CHANGES.append("execution auth-cookie: added")
        if SPI not in by_provider:
            api(c, "POST", f"/authentication/executions", json={"provider": SPI})
            execs = api(c, "GET", f"/authentication/flows/{FLOW_ALIAS}/executions").json()
            by_provider = {e.get("providerId"): e for e in execs if e.get("providerId")}
            CHANGES.append(f"execution {SPI}: added")

        # requirement ALTERNATIVE у обоих
        for prov, prio in (("auth-cookie", 10), (SPI, 20)):
            e = by_provider.get(prov)
            if e and (e.get("requirement") != "ALTERNATIVE" or e.get("priority") != prio):
                api(c, "PUT", f"/authentication/executions/{e['id']}", json={
                    "requirement": "ALTERNATIVE", "priority": prio,
                })
                CHANGES.append(f"execution {prov}: requirement/priority set")

        # конфиг SPI
        wanted_cfg = {
            "verificationServiceUrl": VERIFY_SERVICE_URL,
            "serviceApiKey": VERIFY_API_KEY,
            "userMode": "require",
        }
        spi_exec = by_provider.get(SPI)
        if spi_exec:
            detail = api(c, "GET", f"/authentication/executions/{spi_exec['id']}").json()
            cfgs = detail.get("configuration") or {}
            if cfgs.get("alias") == cfg_alias and cfgs.get("config", {}).get("serviceApiKey") == VERIFY_API_KEY:
                print(f"execution {SPI} config: ok")
            else:
                api(c, "POST", f"/authentication/executions/{spi_exec['id']}/config", json={
                    "alias": cfg_alias, "config": wanted_cfg,
                })
                CHANGES.append(f"execution {SPI}: config {cfg_alias} set")

        # 4) UserProfile: phoneNumber (view/edit — только админ)
        up = api(c, "GET", "/users/profile").json()
        if not any(a.get("name") == "phoneNumber" for a in up.get("attributes", [])):
            up["attributes"].append({
                "name": "phoneNumber",
                "displayName": "${phoneNumber}",
                "validations": {},
                "permissions": {"view": ["admin"], "edit": ["admin"]},
                "multivalued": False,
            })
            api(c, "PUT", "/users/profile", json=up)
            CHANGES.append("user profile: phoneNumber attribute added")
        else:
            print("user profile: phoneNumber ok")

    if CHANGES:
        print("APPLIED:")
        for ch in CHANGES:
            print(" -", ch)
    else:
        print("nothing to change — realm already configured")


if __name__ == "__main__":
    main()
