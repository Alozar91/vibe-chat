/**
 * Экран входа (этап 2, Docs/android.md §3.2): нативная форма, ROPC.
 * Пароль не покидает приложение, кроме как в KC token endpoint (direct grant).
 *
 * Вход по номеру (§20.7): разворачивает поле телефона → Custom Tab с флоу
 * mobile-phone (phone-browser, §20) → звонок → сессия. Ошибки SPI KC
 * показывает в браузере; в приложение приходит redirect с error / отмена.
 */

import { useState } from "react";
import {
  ActivityIndicator,
  KeyboardAvoidingView,
  Platform,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";
import { router } from "expo-router";
import { ApiError } from "../src/services/api-client";
import { AuthError } from "../src/services/kc-auth";
import { login, loginByPhone } from "../src/services/session-service";
import { theme, useThemedStyles } from "../src/theme";

export default function Login() {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [phoneOpen, setPhoneOpen] = useState(false);
  const [phone, setPhone] = useState("");
  const styles = useStyles();

  const submit = async () => {
    if (!username.trim() || !password) {
      setError("Введите логин и пароль");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await login(username.trim(), password);
      router.replace("/(app)/chats");
    } catch (e) {
      if (e instanceof AuthError) {
        if (e.error === "invalid_grant") setError("Неверный логин или пароль");
        else if (e.error === "network_error") setError("Keycloak недоступен — проверьте сеть");
        else setError(`Ошибка входа: ${e.errorDescription}`);
      } else if (e instanceof ApiError && e.status === 0) {
        setError("Нет соединения с бэкендом");
      } else {
        setError("Ошибка входа");
      }
    } finally {
      setBusy(false);
    }
  };

  const submitPhone = async () => {
    // SPI нормализует (7XXXXXXXXXX); передаём как ввели без пробелов —
    // невалидный номер SPI покажет свою ошибку в браузере.
    const hint = phone.replace(/[^\d+]/g, "") || undefined;
    setBusy(true);
    setError(null);
    try {
      await loginByPhone(hint);
      router.replace("/(app)/chats");
    } catch (e) {
      if (e instanceof AuthError) {
        if (e.error === "phone_login_cancelled" || e.error === "pkce_cancelled") {
          setError("Вход по номеру отменён");
        } else if (e.error === "network_error") {
          setError("Keycloak недоступен — проверьте сеть");
        } else {
          setError(`Ошибка входа: ${e.errorDescription}`);
        }
      } else {
        setError("Ошибка входа по номеру");
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <KeyboardAvoidingView
      style={styles.container}
      behavior={Platform.OS === "android" ? undefined : "padding"}
    >
      <Text style={styles.title}>Вход</Text>

      <TextInput
        style={styles.input}
        placeholder="Логин"
        autoCapitalize="none"
        autoCorrect={false}
        value={username}
        onChangeText={setUsername}
        editable={!busy}
      />
      <TextInput
        style={styles.input}
        placeholder="Пароль"
        secureTextEntry
        value={password}
        onChangeText={setPassword}
        editable={!busy}
      />

      {error ? <Text style={styles.error}>{error}</Text> : null}

      <Pressable style={[styles.button, busy && styles.buttonDisabled]} onPress={submit} disabled={busy}>
        {busy ? <ActivityIndicator color="#fff" /> : <Text style={styles.buttonText}>Войти</Text>}
      </Pressable>

      <Pressable
        style={styles.phoneToggle}
        onPress={() => {
          setPhoneOpen((v) => !v);
          setError(null);
        }}
        disabled={busy}
      >
        <Text style={styles.link}>{phoneOpen ? "Войти по логину" : "Войти по номеру телефона"}</Text>
      </Pressable>

      {phoneOpen ? (
        <View style={styles.phoneBlock}>
          <Text style={styles.phoneHint}>
            Позвоните на номер, который покажет страница подтверждения, — вход выполнится автоматически.
          </Text>
          <TextInput
            style={styles.input}
            placeholder="Ваш номер (например 79191234567)"
            keyboardType="phone-pad"
            value={phone}
            onChangeText={setPhone}
            editable={!busy}
          />
          <Pressable style={[styles.button, busy && styles.buttonDisabled]} onPress={submitPhone} disabled={busy}>
            {busy ? <ActivityIndicator color="#fff" /> : <Text style={styles.buttonText}>Продолжить</Text>}
          </Pressable>
        </View>
      ) : null}

      <Pressable onPress={() => router.push("/register")} disabled={busy}>
        <Text style={styles.link}>Создать аккаунт</Text>
      </Pressable>
    </KeyboardAvoidingView>
  );
}

const useStyles = () => useThemedStyles(() => StyleSheet.create({
  container: { flex: 1, justifyContent: "center", padding: 24, gap: 12, backgroundColor: theme.colors.background },
  title: { fontSize: 28, fontWeight: "700", textAlign: "center", marginBottom: 16, color: theme.colors.text },
  input: {
    borderWidth: 1,
    borderColor: theme.colors.border,
    borderRadius: 8,
    paddingHorizontal: 14,
    paddingVertical: 12,
    fontSize: 16,
    backgroundColor: theme.colors.background,
    color: theme.colors.text,
  },
  button: {
    backgroundColor: theme.colors.primary,
    borderRadius: 8,
    paddingVertical: 14,
    alignItems: "center",
    marginTop: 8,
  },
  buttonDisabled: { opacity: 0.6 },
  buttonText: { color: theme.colors.primaryText, fontSize: 16, fontWeight: "600" },
  error: { color: theme.colors.danger, fontSize: 14, textAlign: "center" },
  phoneToggle: { marginTop: 4 },
  phoneBlock: { gap: 4 },
  phoneHint: {
    fontSize: 13,
    color: theme.colors.textSecondary,
    textAlign: "center",
    marginBottom: 4,
  },
  link: { color: theme.colors.primary, fontSize: 15, textAlign: "center", marginTop: 8 },
}));
