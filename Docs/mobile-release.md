# Релизная сборка мобильного приложения (Android)

> Ранбук сборки и раздачи release-APK. Архитектурный контекст — `Docs/android.md` (§4 — идентификация и версии, §3.7 — env-конфиг, §3.8 — гейт версии, §9 — грабли); продуктовая правда — `Docs/concept.md`. Этот файл — пошаговая процедура: что, в каком порядке и как проверить.

## 1. Предпосылки (один раз, эта машина)

| Компонент | Значение | Где |
|---|---|---|
| JDK 17 | `~/.local/opt/jdk-17.0.21.1+2` | `JAVA_HOME` в `~/.profile` |
| Android SDK | `~/.local/opt/android-sdk` (platforms;android-35, build-tools;35.0.0, ndk;27.1.12297006) | `ANDROID_HOME` в `~/.profile` |
| Gradle-зеркала | нужны **только Windows-сборкам**: `C:\Users\SeregaPC\.gradle\init.d\mirrors.gradle` | из WSL не читается (`dl.google.com` отсюда доступен) |
| Keystore | `mobile/android/keystores/` — вне git | см. §3 |

Перед сборкой: `. ~/.profile` (WSL), `node_modules` на месте, `tsc --noEmit` зелёный.

## 2. Версии — правило бампа

- `versionName` — семантическая, `versionCode` — монотонный счётчик, **бамп на каждой release-сборке**, в **двух местах синхронно**:
  - `mobile/app.json` → `expo.version` и `expo.android.versionCode`
  - `mobile/android/app/build.gradle` → `versionCode` / `versionName` (~строки 95–96)
- Текущее состояние: **`1.0.12` / code `13`** (`… → 1.0.9`/10 → 1.0.10/11 (внутр.) → 1.0.11/12 (внутр., тест самообновления) → **`1.0.12`/13, раздаётся**; 1.0.10 — обновление изнутри: секция «Обновление» в профиле — проверка версии + скачивание APK со стенда + запуск системного установщика (§8.2); 1.0.7–1.0.9 — фикс нативных Stack-хедеров и SafeArea chats).
- Клиент сравнивает с сервером `versionName` (семантика X.Y.Z, `src/services/app-version.ts`); `versionCode` в гейте не участвует.

```bash
cd mobile
sed -i 's/versionCode 2/versionCode 3/; s/versionName "1.0.1"/versionName "1.0.2"/' android/app/build.gradle
python3 - <<'EOF'
import json
p = 'app.json'
d = json.load(open(p))
d['expo']['version'] = '1.0.2'
d['expo']['android']['versionCode'] = 3
json.dump(d, open(p, 'w'), indent=2, ensure_ascii=False)
open(p, 'a').write('\n')
EOF
```

## 3. Keystore (подпись)

- **С 2026-12-02 канонический ключ сгенерирован на СЕРВЕРЕ** (стенд merch-vibe.ru): `mobile/android/keystores/vibe-release.keystore` + `keystores/keystore.properties` (RSA 2048, PKCS12, alias `vibe-release`, DN `CN=Vibe Chat Release, OU=IT, O=Vibe Chat, C=RU`, валидность ~30 лет), chmod 600, оба вне git; **бэкап на сервере**: `/root/.local/opt/keystore-backup/vibe-chat/`. Сборка release возможна прямо на сервере (JDK 21 `/opt/jdk/jdk-21.0.5+11`, SDK `/opt/android-sdk`, Gradle `--no-daemon -Dorg.gradle.jvmargs="-Xmx1536m -XX:MaxMetaspaceSize=512m"`, 2 vCPU ≈ 40 мин холодная / ~4 мин тёплая).
- **Старый ключ (сборки 1.0.0–1.0.4, жил на dev-машине) — устарел**: APi-обновления 1.0.5+/новее поверх 1.0.0–1.0.4 блокируются сменой подписи (INSTALL_FAILED_UPDATE_INCOMPATIBLE) — сначала uninstall (проверено на эмуляторе 2026-12-02). Хранить старый ключ больше не нужно.
- Потеря keystore = пользователи не смогут обновиться поверх (смена подписи блокирует установку) — только uninstall/reinstall с потерей локального кэша и push-токенов.
- `build.gradle` читает `keystores/keystore.properties`; без них AGP падает на `:app:packageRelease` (`SigningConfig "release" is missing required property "storeFile"` — НЕ unsigned-APK, как говорилось ранее) — это осознанный сигнал «окружение не настроено», молча подписывать debug-ключом нельзя.
- После генерации нового ключа — сразу бэкап вне машины; обновления поверх работают только при совпадении подписи.

## 4. Сборка

Каноническая площадка сборки с 2026-12-02 — **сервер** (keystore и SDK там; на dev-машине больше не собрать — ключа нет):

```bash
# сервер (root@merch-vibe.ru): JAVA_HOME=/opt/jdk/jdk-21.0.5+11, ANDROID_HOME=/opt/android-sdk
cd /root/vibe-chat/mobile/android
JAVA_HOME=/opt/jdk/jdk-21.0.5+11 ANDROID_HOME=/opt/android-sdk ./gradlew assembleRelease \
  --no-daemon -Dorg.gradle.jvmargs="-Xmx1536m -XX:MaxMetaspaceSize=512m"
# → app/build/outputs/apk/release/app-release.apk (2 vCPU: ~40 мин холодная, ~4 мин тёплая)
# ВАЖНО: -Xmx в CLI нельзя (Unknown command-line option '-X') — только через -Dorg.gradle.jvmargs;
# память: 2 vCPU / 7 ГБ + swap 6 ГБ (без swap холодная сборка OOM-ится)

cp app/build/outputs/apk/release/app-release.apk /opt/vibe/downloads/vibe-chat-latest.apk
chmod 644 /opt/vibe/downloads/vibe-chat-latest.apk
# → сразу доступно по https://<домен>/chat/downloads/vibe-chat-latest.apk (§8.1)
```

Dev-машина (если сборка там когда-нибудь понадобится снова): скопировать оба файла из бэкапа в `mobile/android/keystores/`, затем `. ~/.profile && cd mobile/android && ./gradlew assembleRelease` — артефакт сохраняется с именем версии (`cp … ~/.local/opt/apk/vibe-chat/vibe-chat-<version>.apk`). Если правился нативный код (манифест, gradle, нативные зависимости) — сборка подхватит сама; если правился **только JS** — Gradle может посчитать таск up-to-date, см. §7 «env не запёкся».

## 5. Проверка артефакта (перед раздачей)

```bash
cd mobile/android
BT=~/.local/opt/android-sdk/build-tools/35.0.0

# 1) версия и package
$BT/aapt dump badging app/build/outputs/apk/release/app-release.apk | grep '^package'
# → versionCode='N' versionName='X.Y.Z' — совпадает с бампом

# 2) подпись — наш сертификат, не debug
$BT/apksigner verify --print-certs app/build/outputs/apk/release/app-release.apk | head -2
# → CN=Vibe Chat Release, OU=IT, O=Vibe Chat, C=RU

# 3) статический env: с 1.0.3 конфиг ДИНАМИЧЕСКИЙ (экран подключения) — статических
#    EXPO_PUBLIC_* в бандле быть НЕ должно:
unzip -p app/build/outputs/apk/release/app-release.apk assets/index.android.bundle \
  | strings | grep -c "EXPO_PUBLIC_API_BASE"
# → 0 (наличие = в бандл попала старая сборка — собирать бессмысленно)

# 4) dev-override LiveKit не запёкся (инцидент 2026-12-01: с запечённым
#    ws://10.0.2.2:7880 звонки в release не работают ни на одном сервере —
#    телефон коннектится к несуществующему адресу, на сервере ноль следов
#    сигналинга). Код с 1.0.5 применяет override только к dev-адресам сервера,
#    но чистый release должен собираться вообще без него:
unzip -p app/build/outputs/apk/release/app-release.apk assets/index.android.bundle \
  | strings | grep -c "10.0.2.2:7880"
# → 0 (перед release-сборкой убрать EXPO_PUBLIC_LIVEKIT_URL из mobile/.env)
```

Smoke на эмуляторе: uninstall старого → `adb install` → экран подключения (release
требует https, кроме dev-адресов localhost/10.0.2.2 — зеркалит NSC) → подключить
сервер → логин → чаты → отправка сообщения. Приложение требует https, кроме dev-адресов
`localhost`/`10.0.2.2` (зеркалит cleartext-исключения NSC — эмулятор/adb reverse).

## 6. Установка и проверка обновления поверх

```bash
# обновление поверх (та же подпись) — данные/кэш/сессия сохраняются
adb -s <device> install -r ~/.local/opt/apk/vibe-chat/vibe-chat-<version>.apk

# смена подписи (debug ↔ release) поверх невозможна — сначала uninstall
```

MIUI (Xiaomi): при первой `adb install` на экране телефона — системное «Установить это приложение через USB?» → тап **«Установить»** (опционально «Запомнить выбор»); иначе «Отклонен запрос на установку».

Проверено (2026-11-26): 1.0.0 → 1.0.1 `install -r` на эмуляторе и телефоне — обновление работает, сессия и чаты на месте; смоук обеих сторон (эмулятор — admin, телефон — pushtest1).

## 7. Гейт версии — как проверить (e2e)

1. На бэкенде задать минимум: дописать в `backend/.env` `APP_MIN_APP_VERSION=99.0.0`, перезапустить uvicorn.
2. Холодный старт приложения → блокирующий экран «Требуется обновление» (текст содержит own/min версии, «Проверить снова»).
3. Убрать переменную, перезапустить бэкенд → тап «Проверить снова» → приложение открывается **без рестарта**.
4. Fail-open (проверено тем же прогоном): `min_version` пуст или сервер недоступен → приложение работает.

Нелинейность: экран блокирует **всё** (вход и навигация недоступны) — это сознательно; ссылка на скачивание берётся из `EXPO_PUBLIC_APP_DOWNLOAD_URL`, не задана — «Ссылку на новую версию выдаёт администратор».

## 8. Раздача

- APK с собственного keystore **не требует** Google Play, аккаунта разработчика ($25) и Google-аккаунта у пользователей. Единственный Google-аккаунт в проекте — Firebase (FCM-пуши, уже настроен); пуши работают и для sideload-APK, но только на устройствах с Google Play Services.
- Каналы: прямая ссылка на APK (стенд/HTTP-сервер), MDM, ручная передача. Пользователь один раз включает «Установка неизвестных приложений» для браузера/проводника; Play Protect может предупредить — «всё равно установить».
- Ссылка для гейта: `EXPO_PUBLIC_APP_DOWNLOAD_URL` (запекается при сборке; не задана — текст-подсказка). Обновление в рантайме (баннер «доступна новая версия») — отложено (§3.8 андроид-дока).

### 8.1 Раздача со стенда (реализовано 2026-12-01, APK выложен 2026-12-02)

- Файл на хосте: `/opt/vibe/downloads/vibe-chat-latest.apk` — **имя стабильное**, при новом релизе файл подменяется (`cp`, `chmod a+r`), ссылки не меняются. Выложен 1.0.6 (code 7), проверено скачиванием в Chrome эмулятора (141 725 028 байт байт-в-байт, предупреждение «File might be harmful» — штатное для сторонних APK, «Download anyway»).
- Системный nginx: `location /chat/downloads/ { alias /opt/vibe/downloads/; default_type application/vnd.android.package-archive; add_header Content-Disposition "attachment" always; add_header Cache-Control "no-store"; }` — длинный префикс перебивает `location /chat/` (прокси на frontend-контейнер); без кэша, т.к. файл обновляется под тем же именем.
- Веб-страница входа: постоянная ссылка «Скачать приложение для Android (APK)» → `BASE_URL + downloads/vibe-chat-latest.apk` (относительная — работает на любом self-host с тем же раскладом; файла нет → 404). Точка правки — `frontend/src/pages/LoginPage.tsx` (`APK_URL`).
- Баннер обновления в мобильном: `APP_DOWNLOAD_URL` в `server.env` → `GET /server/info` → `app_download_url` (§19.4); он же `EXPO_PUBLIC_APP_DOWNLOAD_URL`-замена для гейта новых сборок (гейт берёт URL из профиля сервера).
- MIME `application/vnd.android.package-archive` в `/etc/nginx/mime.types` отсутствует — задаётся `default_type` в location.

### 8.2 Обновление изнутри приложения (реализовано 2026-12-02, 1.0.10; e2e 1.0.11 → 1.0.12)

- **Где**: профиль → «Обновление»: строка «Версия X (code)» + кнопка «Проверить обновления» (`src/components/update-section.tsx`, сервис `src/services/updater.ts`). Проверка — тот же `GET /app/version`, что баннер при старте; `latest > own` (семантика) + есть `app_download_url` из `/server/info` → «Доступна версия X» + «Скачать и установить».
- **Механика**: скачивание `expo-file-system.createDownloadResumable` в кэш приложения (`vibe-chat-update.apk`, прогресс % в UI) → `getContentUriAsync` (FileProvider expo-file-system, authority `{package}.FileSystemFileProvider`) → `expo-intent-launcher.startActivityAsync("android.intent.action.VIEW", {data, type: apk, flags: FLAG_GRANT_READ_URI_PERMISSION})` → системный установщик.
- **Манифест**: `<uses-permission android:name="android.permission.REQUEST_INSTALL_PACKAGES"/>` (добавлен вручную в AndroidManifest.xml — prebuild не перезапускаем; продублирован в app.json android.permissions для будущих prebuild). При первом запуске установщика система сама покажет «Allow from this source?» → тумблер → возврат к установке (на AOSP 15 подтверждено: после выдачи разрешения установщик возвращается сам); наш UI на ошибке intent'а даёт кнопку «Настройки установки» (`ACTION_MANAGE_UNKNOWN_APP_SOURCES` + `package:` data).
- **versionCode обязан расти**: установщик не принимает ту же версию («App not installed as package appears to be invalid» при повторной установке той же code) — обновление возможно только на строго больший code (правило бампа §2 это и так обеспечивает).
- **Зависимость**: `expo-intent-launcher` ставился командой `npx expo install` (не `npm install` — свежая версия 58.x ломает expo-modules-autolinking SDK 53: «Field 'version' is required … Publication»; нужна SDK-версия 12.1.5).
- **e2e (эмулятор API 35)**: 1.0.11 → проверка (сервер latest=1.0.12) → скачивание 142 МБ → установщик → выдача «Allow from this source» → Update → «App installed» → versionCode=13; сессия пережила обновление; повторная проверка — «У вас последняя версия (1.0.12)». На сервере `APP_LATEST_APP_VERSION=1.0.12` — баннер при старте тоже ведёт на новый APK.

## 9. Известные грабли

- **env не запёкся** → «EXPO_PUBLIC_… не задан» при старте release-сборки. Причина: доступ к env в коде — **только статический** (`process.env.EXPO_PUBLIC_X`); babel-инлайнер Expo не разворачивает динамические `process.env['EXPO_PUBLIC_' + name]` (в debug его выручает рантайм-гидратация от dev-сервера, в release её нет). Лечение: статические обращения в `config.ts`; проверка — §5 п.3. Если Gradle не пересобрал бандл после правки только конфига/env — дёрнуть содержимое JS-файла (Gradle хеширует контент, `touch` не помогает) или `./gradlew createBundleReleaseJsAndAssets --rerun-tasks`.
- **Cleartext в release** — сеть режется NSC (`app/src/main/res/xml/network_security_config.xml`): https обязателен по умолчанию, cleartext разрешён только `localhost` (adb reverse), `10.0.2.2` (эмулятор), `192.168.1.64` (dev-LiveKit, машинно-специфичен — при смене машины править XML). Симптом: fetch/WS молча падают в release при рабочем debug. Новый dev-хост — добавить в XML.
- **Корни CA (с 1.0.4)** — NSC base-config содержит `<trust-anchors>`: `system` + зашитые корни `res/raw/*.pem` (первый — GlobalSign Root R46: цепочка merch-vibe.ru замыкается только на него, в Android-хранилище MIUI/125 корней его нет — RN/OkHttp не доверяли TLS стенда при рабочем Chrome; диагностика — `openssl s_client -showcerts` до корня + `subject_hash_old` grep по `/system/etc/security/cacerts/` на телефоне). Хостеру с чужим экзотичным сертификатом на старом Android — либо Let's Encrypt (ISRG Root X1 есть везде с 7.1), либо прислать корень — добавить PEM + `<certificates src="@raw/..."/>` + пересборка. Ошибка в PEM/синтаксисе NSC = падение ВСЕХ https-запросов в релизе — после правки обязательно смоук-подключение.
- **debug-версия поверх release** (и наоборот) — не ставится: сначала `uninstall` (потеря локального состояния ожидаема).
- **Prebuild затирает ручные правки** `android/app/build.gradle` (signing) и манифеста (NSC) — `android/` в git; после `expo prebuild` сверить §3 и NSC заново.
- Пуши: push-токены переживают обновление (Keystore/MMKV сохраняются), но не uninstall.
