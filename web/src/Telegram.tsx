import { useState, useEffect, useRef } from "react";
import { api, useGet } from "./api";

export type Connection = {
  state: string;
  image?: string;
  retry?: number;
  expires?: string;
};

const messages: Record<string, string> = {
  refreshing: "Обновляем QR-код…",
  limited: "Telegram временно ограничил вход.",
  unknown_key:
    "Telegram не распознал сессию. Повторим подключение автоматически. Если ошибка останется, завершите сеанс WarData в разделе «Устройства» на телефоне перед сбросом.",
  idle: "Не подключён",
  manual: "Подключён через командную строку. Управляйте сеансом в терминале.",
  unreadable:
    "Не удалось открыть сессию. Проверьте профиль Windows. Перед сбросом завершите сеанс WarData в Telegram в разделе «Устройства».",
  save_failed:
    "Не удалось сохранить сессию. Если в Telegram в разделе «Устройства» остался сеанс WarData, завершите его перед новым входом.",
  starting: "Запрашиваем QR-код…",
  qr: "Вход по QR-коду",
  password: "Требуется двухэтапная аутентификация",
  incorrect: "Неверный облачный пароль. Попробуйте ещё раз.",
  checking: "Проверяем пароль…",
  saving: "Сохраняем сессию…",
  waiting: "Вход выполнен. Ждём процесс чтения WarData.",
  connecting: "Подключаемся к Telegram…",
  connected: "Подключён · можно проверять каналы",
  busy: "Вход начат в другом сеансе администратора.",
  disconnecting: "Отключаем сессию WarData…",
  logout_failed:
    "Не удалось завершить сеанс в Telegram. Повторим автоматически.",
  offline: "Нет связи с Telegram. Повторим подключение автоматически.",
  unconfigured:
    "Сначала добавьте параметры приложения Telegram через tools.telegram_app.",
  expired: "Время входа истекло. Запросите новый код.",
  failed: "Не удалось войти. Проверьте сеть и параметры приложения.",
};

function useTelegram() {
  const [v, set] = useState(0);
  const result = useGet<Connection>("telegram", v);
  const state = result.data?.state;
  const delay = [
    "connected",
    "idle",
    "unconfigured",
    "manual",
    "save_failed",
    "unreadable",
    "failed",
    "expired",
  ].includes(state || "")
    ? 10000
    : 1250;
  useEffect(() => {
    const timer = setInterval(() => set((n) => n + 1), delay);
    return () => clearInterval(timer);
  }, [delay]);
  return { ...result, refresh: () => set((n) => n + 1) };
}

export function Telegram({
  onConnection,
}: {
  onConnection: (connected: boolean) => void;
}) {
  const { data, error, refresh } = useTelegram();
  const field = useRef<HTMLInputElement>(null);
  const panel = useRef<HTMLElement>(null);
  const [failure, fail] = useState("");
  const [pending, busy] = useState(false);
  const state = data?.state || "";
  useEffect(() => {
    fail("");
    onConnection(state === "connected" || state === "manual");
    if (
      document.activeElement === document.body ||
      panel.current?.contains(document.activeElement)
    )
      field.current?.focus();
  }, [state, onConnection]);
  const canStart = ["idle", "expired", "failed", "save_failed"].includes(state);
  const canCancel = [
    "starting",
    "refreshing",
    "qr",
    "password",
    "incorrect",
    "checking",
  ].includes(state);
  const canDisconnect = [
    "connected",
    "offline",
    "waiting",
    "connecting",
  ].includes(state);
  async function send(action: string, body: object = {}) {
    busy(true);
    fail("");
    try {
      await api("telegram/" + action, body);
    } catch (e) {
      fail((e as Error).message);
    } finally {
      busy(false);
      refresh();
    }
  }
  return (
    <section ref={panel} className="telegram" aria-label="Подключение Telegram">
      <div className="between">
        <div>
          <h2>Telegram</h2>
          <span id="telegram-status" role="status">
            {messages[state] ||
              (error ? "Нет связи с WarData" : "Проверяем подключение…")}
          </span>
          {state === "limited" && (
            <span> Повторный вход через {data?.retry} с</span>
          )}
          {canStart && (
            <small className="telegram-hint">
              Откройте WarData на компьютере, а Telegram — на телефоне.
            </small>
          )}
        </div>
        {canStart && (
          <button
            disabled={pending}
            className="primary"
            onClick={() => send("start")}
          >
            Подключить Telegram по QR
          </button>
        )}
        {canCancel && (
          <button disabled={pending} onClick={() => send("cancel")}>
            Отменить вход
          </button>
        )}
        {["unreadable", "unknown_key"].includes(state) && (
          <button
            disabled={pending}
            onClick={() => {
              if (
                window.confirm(
                  "Вы завершили сеанс WarData в Telegram? Будет удалён только местный файл сессии. Архив сохранится.",
                )
              )
                void send("forget");
            }}
          >
            Сбросить локальную сессию
          </button>
        )}
        {canDisconnect && (
          <button
            disabled={pending}
            onClick={() => {
              if (
                window.confirm(
                  "Завершить сеанс WarData в Telegram? Сбор остановится. Архив останется на диске.",
                )
              )
                send("disconnect");
            }}
          >
            Отключить Telegram
          </button>
        )}
      </div>
      {(state === "qr" || state === "refreshing") && (
        <div className="row telegram-qr">
          <LoginCode image={data?.image} expires={data?.expires} />
          <div>
            <h3>Откройте Telegram на телефоне</h3>
            <ol>
              <li>В настройках выберите «Устройства».</li>
              <li>Нажмите «Подключить устройство».</li>
              <li>Наведите камеру на код и подтвердите вход.</li>
            </ol>
            <small>
              Код обновляется автоматически. Не пересылайте его другим людям.
            </small>
          </div>
        </div>
      )}
      {["password", "incorrect"].includes(state) && (
        <form
          className="row"
          onSubmit={(e) => {
            e.preventDefault();
            const password = new FormData(e.currentTarget).get("password");
            e.currentTarget.reset();
            field.current?.focus();
            void send("password", { password });
          }}
        >
          <label>
            Облачный пароль Telegram
            <input
              ref={field}
              aria-invalid={state === "incorrect"}
              aria-describedby={
                state === "incorrect" ? "telegram-status" : undefined
              }
              type="password"
              autoComplete="off"
              name="password"
              maxLength={512}
              required
            />
          </label>
          <button className="primary" disabled={pending}>
            Подтвердить вход
          </button>
          <small>WarData не сохраняет пароль.</small>
        </form>
      )}
      {(failure || error) && <p role="alert">{failure || error}</p>}
    </section>
  );
}

function LoginCode({ image, expires }: { image?: string; expires?: string }) {
  const [now, tick] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => tick(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const left = Math.ceil((Date.parse(expires || "") - now) / 1000);
  return (
    <figure>
      {image && left > 0 ? (
        <>
          <img alt="QR-код для входа в WarData" src={image} />
          <figcaption>Обновление через {left} с</figcaption>
        </>
      ) : (
        <>
          <span className="qr-placeholder" aria-hidden="true" />
          <figcaption>Обновляем код…</figcaption>
        </>
      )}
    </figure>
  );
}
