/**
 * Вход по номеру телефона (§21.3): полностью внутри приложения, без браузера
 * и без Keycloak. Поток:
 *   1) номер → POST /auth/phone/start (аккаунт должен существовать)
 *   2) экран «позвоните на номер 8-800…» (кнопка tel:) — владение SIM = исходящий
 *      звонок; вебхук Plusofon подтверждает; poll статуса раз в 3 с
 *   3) verified → POST /auth/phone/complete → токены → чаты
 * При MOCK-сервере звонок эмулируется кнопкой «Симулировать звонок».
 */

import { useCallback, useEffect, useRef, useState } from "react";
import {
  ActivityIndicator,
  KeyboardAvoidingView,
  Linking,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { router } from "expo-router";
import { ApiError, apiClient as api } from "../src/services/api-client";
import { loginWithPhoneVerification } from "../src/services/session-service";
import { formatRuPhone, normalizeRuPhoneDigits } from "../src/lib/format";
import { theme, useThemedStyles } from "../src/theme";

interface PhoneStart {
  verification_id: string;
  call_number: string;
  ttl: number;
  mock: boolean;
  will_register: boolean;
}

interface PhoneStatus {
  status: "pending" | "verified" | "expired" | "consumed";
  call_number: string;
  ttl_left: number;
}


function normalizePhone(raw: string): string | null {
  const digits = raw.replace(/\D/g, "");
  if (digits.length === 11 && digits[0] === "8") return "7" + digits.slice(1);
  if (digits.length === 10) return "7" + digits;
  if (digits.length === 11 && digits[0] === "7") return digits;
  return null;
}

export default function LoginPhone() {
  const styles = useStyles();
  const [phone, setPhone] = useState("");
  const [step, setStep] = useState<"form" | "call" | "completing">("form");
  const [info, setInfo] = useState<PhoneStart | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const alive = useRef(true);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      if (pollRef.current) clearInterval(pollRef.current);
    };
  }, []);

  const stopPoll = () => {
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
  };

  const finish = useCallback(
    async (verificationId: string) => {
      setStep("completing");
      try {
        await loginWithPhoneVerification(verificationId);
        router.replace("/(app)/chats");
      } catch (e) {
        if (alive.current) {
          setError(
            e instanceof ApiError && e.status === 404
              ? "Регистрация на этом сервере закрыта"
              : "Не удалось завершить вход — попробуйте ещё раз",
          );
          setStep("form");
        }
      }
    },
    [],
  );

  const start = async () => {
    const normalized = normalizePhone(phone);
    if (!normalized) {
      setError("Введите номер: 11 цифр, начиная с 7");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const info = await api.post<PhoneStart>("/auth/phone/start", { phone: normalized });
      setInfo(info);
      setStep("call");
      pollRef.current = setInterval(() => void poll(info.verification_id), 3000);
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        setError("Регистрация на этом сервере закрыта — обратитесь к администратору.");
      } else if (e instanceof ApiError && e.status === 429) {
        setError("Слишком много попыток — подождите немного");
      } else {
        setError("Не удалось начать проверку — попробуйте позже");
      }
    } finally {
      setBusy(false);
    }
  };

  const poll = async (verificationId: string) => {
    try {
      const st = await api.get<PhoneStatus>(`/auth/phone/status/${verificationId}`);
      if (!alive.current) return;
      if (st.status === "verified") {
        stopPoll();
        await finish(verificationId);
      } else if (st.status !== "pending") {
        stopPoll();
        setError("Время ожидания истекло — начните заново");
        setStep("form");
      }
    } catch {
      // сетевые сбои poll'а не рвут флоу — следующая попытка через 3 с
    }
  };

  // MOCK: звонок эмулируется через /auth/phone/simulate (только PHONE_MOCK=true)
  const simulateCall = async () => {
    if (!info) return;
    setBusy(true);
    try {
      await api.post("/auth/phone/simulate", { verification_id: info.verification_id });
    } catch {
      setError("Не удалось имитировать звонок");
    } finally {
      setBusy(false);
    }
  };

  const dial = () => {
    if (!info) return;
    const digits = info.call_number.replace(/\D/g, "");
    void Linking.openURL(`tel:${digits}`);
  };

  return (
    <SafeAreaView style={styles.flex} edges={["top", "bottom"]}>
      <KeyboardAvoidingView style={styles.flex} behavior={Platform.OS === "android" ? undefined : "padding"}>
        <ScrollView contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled">
          <Text style={styles.title}>Вход по номеру</Text>

          {step === "form" ? (
            <View style={styles.gap}>
              <TextInput
                style={styles.input}
                placeholder="+7 (999) 123-45-67"
                placeholderTextColor={theme.colors.textSecondary}
                keyboardType="phone-pad"
                value={formatRuPhone(phone)}
                onChangeText={(t) => setPhone(normalizeRuPhoneDigits(t))}
              />
              {error ? <Text style={styles.error}>{error}</Text> : null}
              <Pressable style={[styles.button, busy && styles.buttonDisabled]} onPress={() => void start()} disabled={busy}>
                {busy ? <ActivityIndicator color="#fff" /> : <Text style={styles.buttonText}>Продолжить</Text>}
              </Pressable>
              <Pressable onPress={() => router.back()}>
                <Text style={styles.link}>← Войти по логину</Text>
              </Pressable>
            </View>
          ) : null}

          {step === "call" && info ? (
            <View style={styles.gap}>
              <Text style={styles.text}>Позвоните со своего телефона на номер</Text>
              <Pressable onPress={dial}>
                <Text style={styles.callNumber}>{info.call_number}</Text>
                <Text style={styles.link}>нажмите, чтобы набрать</Text>
              </Pressable>
              <Text style={styles.hint}>
                {info.will_register
                  ? "После звонка аккаунт будет создан автоматически."
                  : "Сбросьте звонок после гудка — вход выполнится автоматически."}
              </Text>
              <ActivityIndicator style={{ marginTop: 8 }} />
              {info.mock ? (
                <Pressable style={[styles.button, busy && styles.buttonDisabled]} onPress={() => void simulateCall()} disabled={busy}>
                  <Text style={styles.buttonText}>Симулировать звонок (MOCK)</Text>
                </Pressable>
              ) : null}
              {error ? <Text style={styles.error}>{error}</Text> : null}
              <Pressable
                onPress={() => {
                  stopPoll();
                  setStep("form");
                }}
              >
                <Text style={styles.link}>← Назад</Text>
              </Pressable>
            </View>
          ) : null}

          {step === "completing" ? (
            <View style={styles.gap}>
              <ActivityIndicator />
              <Text style={styles.text}>Завершаем вход…</Text>
            </View>
          ) : null}
        </ScrollView>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

const useStyles = () =>
  useThemedStyles(() =>
    StyleSheet.create({
      flex: { flex: 1, backgroundColor: theme.colors.background },
      content: { flexGrow: 1, justifyContent: "center", padding: 24, gap: 12 },
      title: { fontSize: 26, fontWeight: "700", textAlign: "center", marginBottom: 8, color: theme.colors.text },
      gap: { gap: 12 },
      text: { color: theme.colors.text, fontSize: theme.font.md, textAlign: "center" },
      hint: { color: theme.colors.textSecondary, fontSize: theme.font.sm, textAlign: "center" },
      input: {
        borderWidth: 1,
        borderColor: theme.colors.border,
        borderRadius: theme.radius.md,
        backgroundColor: theme.colors.surface,
        paddingHorizontal: theme.spacing.md,
        paddingVertical: 12,
        color: theme.colors.text,
        fontSize: theme.font.md,
      },
      callNumber: {
        color: theme.colors.primary,
        fontSize: 24,
        fontWeight: "700",
        textAlign: "center",
      },
      error: { color: theme.colors.danger, fontSize: theme.font.sm, textAlign: "center" },
      button: {
        backgroundColor: theme.colors.primary,
        borderRadius: theme.radius.md,
        paddingVertical: 12,
        alignItems: "center",
      },
      buttonDisabled: { opacity: 0.5 },
      buttonText: { color: theme.colors.primaryText, fontSize: theme.font.md, fontWeight: "600" },
      link: { color: theme.colors.primary, fontSize: theme.font.sm, textAlign: "center", paddingVertical: 6 },
    })
  );
