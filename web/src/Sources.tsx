import { useRef, useEffect, useState, useCallback } from "react";
import { api, date, useGet } from "./api";
import { ChannelPicker } from "./ChannelPicker";
import { TextAnalysis } from "./TextAnalysis";
import { Telegram } from "./Telegram";
export type Flags = { photo: boolean; video: boolean; audio: boolean };
type Rules = {
  text_analysis: boolean | null;
  save_media: boolean;
  send_openai: boolean;
  zarya: boolean;
  share_reader: boolean;
  media_analysis: Flags;
  include: string[];
  exclude: string[];
  hide: string[];
  forwards: boolean;
  enrich: boolean;
  daily: number;
  interval: number;
  language: string;
  unknown: string;
  since: string | null;
  through: string | null;
  kinds: string[];
};
export type Source = {
  id: number;
  handle: string;
  title: string;
  version: number;
  media_analysis: Flags;
  rules: Rules;
  origin: string;
  local_settings: boolean;
  valid_until: string | null;
  effective: Record<string, string>;
  permissions: string[];
  readers: string[];
  paused: boolean;
  hidden: boolean;
  total: number;
  external_id: string;
  checked: string | null;
};
type Preview = {
  id: string;
  handle: string;
  origin: string;
  title: string;
  external_id: string;
  error?: string;
};
const kinds = { photo: "Фото", video: "Видео", audio: "Аудио" };
const flags = Object.keys(kinds) as (keyof Flags)[];
const mediaTypes: Record<string, string> = {
  ...kinds,
  text: "Текст",
  file: "Документ",
};
const unknownAction: Record<string, string> = {
  accept: "принять",
  review: "оставить для разбора",
  exclude: "исключить",
};
const analysisStatus: Record<string, string> = {
  pending: "включено",
  skipped_by_rule: "выключено",
  blocked_by_grant: "недоступно",
};
const defaults: Flags = { photo: true, video: true, audio: true };
function Options({
  value,
  change,
}: {
  value: Flags;
  change: (f: Flags) => void;
}) {
  return (
    <fieldset className="media-settings">
      <legend>Анализ моделями</legend>
      {flags.map((k) => (
        <label key={k} className="media-option">
          <input
            type="checkbox"
            checked={value[k]}
            onChange={(e) => change({ ...value, [k]: e.target.checked })}
          />
          {kinds[k]}
        </label>
      ))}
      <small>
        Выключение фото отключит описание и чтение надписей. SHA-256,
        перцептивный хеш и визуальный индекс сохранятся при наличии прав. Для
        речи в видео включите и видео, и аудио.
      </small>
    </fieldset>
  );
}

export function Sources() {
  const [picker, showPicker] = useState(false);
  const [notice, notify] = useState("");
  const [analysis, change] = useState(defaults);
  const [draft, setDraft] = useState<string[]>([]);
  const [draftText, rememberText] = useState(true);
  const [draftMedia, rememberMedia] = useState(false);
  const [manualVersion, nextManual] = useState(0);
  function manual(ids = draft, media = draftMedia, text = draftText) {
    rememberText(!ids.length || text);
    setDraft(ids);
    rememberMedia(ids.length > 0 && media);
    nextManual((n) => n + 1);
    notify("");
    showPicker(false);
    choose(0);
    requestAnimationFrame(() =>
      document.getElementById("channel-handle")?.focus(),
    );
  }
  const [connected, setConnected] = useState(false);
  const connectionChanged = useCallback((value: boolean) => {
    setConnected(value);
    if (!value) {
      showPicker(false);
      setDraft([]);
      rememberMedia(false);
      rememberText(true);
    }
  }, []);
  const [v, refresh] = useState(0),
    [id, choose] = useState(0);
  const { data, error } = useGet<Source[]>("sources", v);
  const [filter, search] = useState("");
  const selected = data?.find((s) => s.id === id);
  function reload(sid: number) {
    notify("");
    choose(sid);
    refresh((n) => n + 1);
  }
  const matches = data?.filter((s) =>
    (s.title + " @" + s.handle).toLowerCase().includes(filter.toLowerCase()),
  );
  return (
    <>
      <div className="between">
        <h1>Источники</h1>
        <div className="row">
          {connected && <button onClick={() => manual()}>По ссылке</button>}
          <button
            className="primary"
            onClick={() => (connected ? showPicker(true) : manual())}
          >
            Добавить канал
          </button>
        </div>
      </div>
      <Telegram onConnection={connectionChanged} />
      {picker && connected && (
        <ChannelPicker
          close={() => {
            setDraft([]);
            rememberMedia(false);
            rememberText(true);
            showPicker(false);
          }}
          manual={manual}
          draft={draft}
          draftMedia={draftMedia}
          draftText={draftText}
          analysis={analysis}
          change={change}
          complete={({ added, skipped }) => {
            showPicker(false);
            setDraft([]);
            rememberMedia(false);
            rememberText(true);
            search("");
            reload(added[0] || 0);
            notify(
              (added.length
                ? "Добавлено каналов: " + added.length + ". Сбор включён."
                : "Новых каналов нет.") +
                (skipped ? " Уже в архиве: " + skipped + "." : ""),
            );
          }}
        />
      )}
      {draft.length > 0 && !picker && (
        <button onClick={() => showPicker(true)}>
          Вернуться к выбору · {draft.length}
        </button>
      )}
      {notice && (
        <p className="note" role="status">
          {notice}
        </p>
      )}
      {error && <p role="alert">{error}</p>}
      <div className="grid">
        <section className="block">
          <label>
            Фильтр каналов
            <input value={filter} onChange={(e) => search(e.target.value)} />
          </label>
          <div>
            {matches?.length === 0 && <p>Каналов нет</p>}
            {matches?.map((s) => (
              <button
                key={s.id}
                className="entry"
                aria-current={s.id === id ? "true" : undefined}
                onClick={() => choose(s.id)}
              >
                <b>
                  {s.title} · {s.handle ? "@" + s.handle : "№ " + s.id}
                </b>
                <small>
                  {s.origin === "synthetic" ? "Учебный · " : ""}
                  {!s.permissions.includes("archive")
                    ? "Сбор выключен"
                    : s.paused
                      ? "Опрос остановлен"
                      : s.permissions.includes("media")
                        ? "Тексты и вложения"
                        : "Только тексты"}{" "}
                  · Публикаций: {s.total} {s.hidden && "· Скрыт"}
                </small>
              </button>
            ))}
          </div>
        </section>
        <aside className="block" key={id + ":" + selected?.version}>
          {selected ? (
            <Editor source={selected} reload={reload} />
          ) : (
            <Create
              key={manualVersion}
              reload={reload}
              connected={connected}
              analysis={analysis}
              change={change}
            />
          )}
        </aside>
      </div>
    </>
  );
}

function Create({
  analysis,
  change,
  reload,
  connected,
}: {
  reload: (id: number) => void;
  connected: boolean;
  analysis: Flags;
  change: (value: Flags) => void;
}) {
  const [origin, mode] = useState("telegram"),
    [textAnalysis, setTextAnalysis] = useState(true),
    [saveMedia, setMedia] = useState(false),
    [handle, type] = useState(""),
    [preview, set] = useState<Preview>(),
    [error, fail] = useState("");
  const [tick, refresh] = useState(0);
  const waiting = !!preview && !preview.external_id && !preview.error;
  const { data, error: issue } = useGet<Preview>(
    waiting ? "sources/preview/" + preview?.id : "",
    tick,
  );
  useEffect(() => {
    if (!waiting) return;
    if (data?.external_id || data?.error) {
      set(data);
      return;
    }
    const id = setTimeout(() => refresh((t) => t + 1), 2500);
    return () => clearTimeout(id);
  }, [waiting, data, tick]);
  return (
    <form
      onSubmit={async (e) => {
        e.preventDefault();
        fail("");
        try {
          if (!preview?.external_id)
            set(await api<Preview>("sources/preview", { handle, origin }));
          else
            reload(
              (
                await api<Source>("sources", {
                  preview_id: preview.id,
                  media_analysis: analysis,
                  start: origin === "telegram",
                  text_analysis: origin === "telegram" && textAnalysis,
                  save_media: origin === "telegram" && saveMedia,
                })
              ).id,
            );
        } catch (e) {
          fail((e as Error).message);
        }
      }}
    >
      <h2>Новый канал</h2>
      <label>
        Тип источника
        <select
          value={origin}
          onChange={(e) => {
            mode(e.target.value);
            set(undefined);
          }}
        >
          <option value="telegram">Telegram · публичный канал</option>
          <option value="synthetic">Учебный канал</option>
        </select>
      </label>
      <label>
        Имя или ссылка
        <input
          id="channel-handle"
          placeholder="@museum"
          required
          value={handle}
          onChange={(e) => {
            type(e.target.value);
            set(undefined);
          }}
        />
      </label>
      {waiting && (
        <p className="note">
          {connected
            ? "Проверяем канал через Telegram…"
            : "Проверка продолжится после подключения Telegram."}
        </p>
      )}
      {preview?.external_id && (
        <p className="note">
          {preview.title} · ID {preview.external_id}
        </p>
      )}
      {origin === "telegram" && (
        <TextAnalysis enabled={textAnalysis} change={setTextAnalysis} />
      )}
      {origin === "telegram" && (
        <label className="check">
          <input
            type="checkbox"
            checked={saveMedia}
            onChange={(e) => setMedia(e.target.checked)}
          />
          Сохранять вложения
        </label>
      )}
      {(origin !== "telegram" || saveMedia) && (
        <Options value={analysis} change={change} />
      )}
      {origin === "telegram" && (
        <small>
          {!connected && "Для проверки подключите Telegram выше. "}
          После добавления начнётся сбор новых публикаций{" "}
          {saveMedia ? "с вложениями" : "без вложений"}. Историю можно загрузить
          отдельно.
        </small>
      )}
      {(error || preview?.error || issue) && (
        <p role="alert">{error || preview?.error || issue}</p>
      )}
      <button
        disabled={
          (waiting && !issue) ||
          (origin === "telegram" && !connected && !preview?.external_id)
        }
        className="primary"
      >
        {preview?.external_id
          ? origin === "telegram"
            ? "Добавить и включить сбор"
            : "Создать источник"
          : "Проверить канал"}
      </button>
    </form>
  );
}

function Editor({
  source: s,
  reload,
}: {
  source: Source;
  reload: (id: number) => void;
}) {
  const [r, set] = useState(() => ({
      ...s.rules,
      text_analysis:
        s.rules.text_analysis ??
        (!s.permissions.length ||
          (s.permissions.includes("openai") && s.rules.enrich)),
    })),
    [error, fail] = useState(""),
    [text, type] = useState(""),
    [example, result] = useState("");
  const settings = useRef<HTMLFormElement>(null);
  const root = "sources/" + s.id + "/";
  async function send(path: string, body: unknown, options?: RequestInit) {
    fail("");
    try {
      await api(root + path, body, options);
      reload(s.id);
    } catch (e) {
      fail((e as Error).message);
    }
  }
  const action = (action: string) => send("actions", { action });
  return (
    <>
      <h2>{s.title}</h2>
      <small>
        ID {s.external_id} · Правила № {s.version} ·{" "}
        {s.checked ? "Проверен " + date(s.checked) : "Ещё не опрашивался"}
      </small>
      {error && (
        <div role="alert">
          {error} <button onClick={() => reload(s.id)}>Перечитать</button>
        </div>
      )}
      {s.permissions.includes("brief") && (
        <details>
          <summary>Получатели брифов Зари</summary>
          <p>
            Один случайный идентификатор для каждого получателя. Управляйте
            передачей данных в настройках канала.
          </p>
          {s.readers
            ?.filter((x) => x.startsWith("zarya:"))
            .map((x) => (
              <p key={x}>
                {x}{" "}
                <button
                  type="button"
                  onClick={() =>
                    send("audience", {
                      audience_id: x.split(":")[1],
                      version: Number(x.split(":")[2]),
                      enable: false,
                    })
                  }
                >
                  Отключить
                </button>
              </p>
            ))}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const f = new FormData(e.currentTarget);
              send("audience", {
                audience_id: f.get("who"),
                version: Number(f.get("grant")),
                enable: true,
              });
            }}
          >
            <label>
              ID получателя · 32 шестнадцатеричных символа
              <input required name="who" pattern="[0-9a-f]{32}" />
            </label>
            <label>
              Версия доступа в Заре
              <input
                required
                name="grant"
                type="number"
                min={1}
                defaultValue={1}
              />
            </label>
            <button>Разрешить брифы</button>
          </form>
        </details>
      )}
      {s.local_settings && !s.permissions.includes("archive") ? (
        <div className="row">
          <button
            className="primary"
            onClick={() => {
              if (settings.current?.reportValidity()) {
                send("actions", {
                  action: "activate",
                  version: s.version,
                  rules: r,
                });
              }
            }}
          >
            Включить сбор
          </button>
          <small>
            Сохраним правила ниже и начнём опрос. История загружается отдельно.
          </small>
        </div>
      ) : (
        <div className="row">
          <button onClick={() => action(s.paused ? "resume" : "pause")}>
            {s.paused ? "Включить опрос" : "Остановить опрос"}
          </button>
          {(!s.local_settings || s.readers.length > 0) && (
            <button onClick={() => action(s.hidden ? "show" : "hide")}>
              {s.hidden ? "Показать читателям" : "Скрыть от читателей"}
            </button>
          )}
        </div>
      )}
      <form
        ref={settings}
        onSubmit={(e) => {
          e.preventDefault();
          send("rules", r, {
            method: "PUT",
            headers: { "If-Match": '"' + s.version + '"' },
          });
        }}
      >
        {s.local_settings && (
          <>
            <TextAnalysis
              enabled={r.text_analysis}
              change={(text_analysis) => set({ ...r, text_analysis })}
            />
            <label className="check">
              <input
                type="checkbox"
                checked={r.save_media}
                onChange={(e) => set({ ...r, save_media: e.target.checked })}
              />
              Сохранять вложения
            </label>
            {!r.save_media && (
              <small>
                В архив и поиск попадают только текст и подписи. Публикации без
                текста пропускаются.
              </small>
            )}
          </>
        )}
        {(!s.local_settings || r.save_media) && (
          <Options
            value={r.media_analysis}
            change={(media_analysis) => set({ ...r, media_analysis })}
          />
        )}
        <div className="formgrid">
          {(["daily", "interval"] as const).map((k) => (
            <label key={k}>
              {k === "daily" ? "Постов в сутки" : "Опрос, секунд"}
              <input
                type="number"
                value={r[k]}
                min={k === "daily" ? 1 : 30}
                max={k === "daily" ? 100000 : 86400}
                required
                onChange={(e) => set({ ...r, [k]: +e.target.value })}
              />
            </label>
          ))}
        </div>
        {(["include", "exclude", "hide"] as const).map((k) => (
          <label key={k}>
            {
              {
                include: "Принять с фразой",
                exclude: "Исключить из сбора",
                hide: "Скрыть в выдаче читателя",
              }[k]
            }{" "}
            · через запятую
            <input
              defaultValue={r[k].join(", ")}
              onChange={(e) =>
                set({
                  ...r,
                  [k]: e.target.value
                    .split(",")
                    .map((x) => x.trim())
                    .filter(Boolean),
                })
              }
            />
          </label>
        ))}
        <label className="check">
          <input
            type="checkbox"
            checked={r.forwards}
            onChange={(e) => set({ ...r, forwards: e.target.checked })}
          />
          Принимать пересылки
        </label>
        {s.local_settings && (
          <details>
            <summary>Дополнительная обработка и доступ</summary>
            <label className="check">
              <input
                type="checkbox"
                checked={r.send_openai}
                onChange={(e) =>
                  set({
                    ...r,
                    send_openai: e.target.checked,
                    zarya: e.target.checked && r.zarya,
                  })
                }
              />
              Разрешить OpenAI для вложений, векторов текста и брифов
            </label>
            <small>
              Запросы к внешним моделям расходуют бюджет. Выбор моделей и лимиты
              задаются в разделе «Модели».
            </small>
            <label className="check">
              <input
                type="checkbox"
                disabled={!r.send_openai}
                checked={r.zarya}
                onChange={(e) => set({ ...r, zarya: e.target.checked })}
              />
              Использовать в брифах Зари через OpenAI
            </label>
            <label className="check">
              <input
                type="checkbox"
                checked={r.share_reader}
                onChange={(e) => set({ ...r, share_reader: e.target.checked })}
              />
              Открыть архив читателям
            </label>
          </details>
        )}
        {(!s.local_settings || r.save_media || r.send_openai) && (
          <label className="check">
            <input
              type="checkbox"
              checked={r.enrich}
              onChange={(e) => set({ ...r, enrich: e.target.checked })}
            />
            {s.local_settings
              ? "Обрабатывать вложения и векторы текста"
              : "Обогащать новые записи"}
          </label>
        )}
        <details>
          <summary>Язык, даты и типы</summary>
          <label>
            Язык
            <select
              value={r.language}
              onChange={(e) => set({ ...r, language: e.target.value })}
            >
              <option value="all">Любой</option>
              <option value="ru">Русский</option>
              <option value="en">Английский</option>
            </select>
          </label>
          <label>
            Неизвестный язык
            <select
              value={r.unknown}
              onChange={(e) => set({ ...r, unknown: e.target.value })}
            >
              <option value="accept">Принять</option>
              <option value="review">Отметить пропуск для разбора</option>
              <option value="exclude">Исключить</option>
            </select>
          </label>
          {(["since", "through"] as const).map((k) => (
            <label key={k}>
              {k === "since" ? "От" : "До включительно"}
              <input
                type="date"
                value={r[k] || ""}
                onChange={(e) => set({ ...r, [k]: e.target.value || null })}
              />
            </label>
          ))}
          <p>Если ничего не выбрано, принимаем все типы.</p>
          {Object.entries(mediaTypes).map(([k, v]) => (
            <label className="check" key={k}>
              <input
                type="checkbox"
                checked={r.kinds.includes(k)}
                onChange={(e) =>
                  set({
                    ...r,
                    kinds: e.target.checked
                      ? [...r.kinds, k]
                      : r.kinds.filter((x) => x !== k),
                  })
                }
              />
              {v}
            </label>
          ))}
        </details>
        <label>
          Тестовая публикация
          <input value={text} onChange={(e) => type(e.target.value)} />
        </label>
        <button
          type="button"
          onClick={() =>
            api<{ decision: string }>("rules/test", {
              rule: r,
              record: {
                key: "test",
                parts: [{ id: 1, text, date: new Date().toISOString() }],
              },
            }).then(
              (x) =>
                result(
                  x.decision === "accept"
                    ? "Пройдёт"
                    : x.decision === "review"
                      ? "Требует разбора"
                      : "Исключена",
                ),
              (err) => fail(err.message),
            )
          }
        >
          Проверить правило
        </button>{" "}
        {example}
        <p>
          <button className="primary">Сохранить правила</button>
        </p>
      </form>
      <details>
        <summary className="warn">Отключить канал и удалить записи</summary>
        <p>
          Будут удалены публикации ({s.total}), редакции, вложения и задания.
          Для подтверждения введите {s.id}/{s.total}
        </p>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            send("actions", {
              action: "revoke",
              confirm: new FormData(e.currentTarget).get("confirm"),
            });
          }}
        >
          <input aria-label="Подтверждение удаления" name="confirm" required />
          <button>Отозвать и удалить</button>
        </form>
      </details>
    </>
  );
}

export function Picker({
  sources,
  onChange,
}: {
  sources: Source[];
  onChange: (s?: Source) => void;
}) {
  const [saved, save] = useState<Source>(),
    [open, toggle] = useState(false),
    [query, type] = useState(""),
    [index, move] = useState(0);
  const matches = sources
    .filter((s) =>
      (s.title + " @" + s.handle + " " + s.id)
        .toLowerCase()
        .includes(query.trim().toLowerCase()),
    )
    .slice(0, 100);
  function choose(s?: Source) {
    save(s);
    type(s ? s.title + " · " + (s.handle ? "@" + s.handle : "№ " + s.id) : "");
    toggle(false);
    onChange(s);
  }
  useEffect(() => {
    if (open)
      document
        .getElementById("choice-" + index)
        ?.scrollIntoView({ block: "nearest" });
  }, [index, open]);
  return (
    <div className="picker-field">
      <label>
        Канал
        <input
          role="combobox"
          aria-controls="channels"
          aria-expanded={open}
          aria-autocomplete="list"
          aria-activedescendant={
            open && matches[index] ? "choice-" + index : undefined
          }
          placeholder="Название или @username"
          value={query}
          onFocus={(e) => e.target.select()}
          onClick={() => {
            if (!query) toggle(true);
          }}
          onChange={(e) => {
            type(e.target.value);
            move(0);
            toggle(true);
            onChange(undefined);
          }}
          onKeyDown={(e) => {
            if (e.key === "Escape") {
              e.preventDefault();
              choose(saved);
            }
            if (e.key === "Enter" && open) {
              e.preventDefault();
              if (matches[index]) choose(matches[index]);
            }
            if (e.key === "ArrowDown" || e.key === "ArrowUp") {
              e.preventDefault();
              toggle(true);
              move((i) =>
                Math.max(
                  0,
                  Math.min(
                    matches.length - 1,
                    i + (e.key === "ArrowDown" ? 1 : -1),
                  ),
                ),
              );
            }
          }}
        />
      </label>
      {open && (
        <ul id="channels" role="listbox">
          {!matches.length && <li role="status">Ничего не найдено</li>}
          {matches.map((s, i) => (
            <li
              key={s.id}
              id={"choice-" + i}
              role="option"
              aria-selected={i === index}
              onClick={() => choose(s)}
            >
              {s.title}
              <small>
                {s.handle ? "@" + s.handle : ""} · ID {s.id}
              </small>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function ImportPage() {
  const { data, error } = useGet<Source[]>("sources");
  const [source, select] = useState<Source>(),
    [mode, change] = useState("latest"),
    [count, set] = useState(100),
    [start, from] = useState(""),
    [end, until] = useState(""),
    [issue, fail] = useState(""),
    [busy, wait] = useState(false);
  const [token, rekey] = useState(() => crypto.randomUUID());
  useEffect(
    () => rekey(crypto.randomUUID()),
    [source, mode, start, end, count],
  );
  return (
    <>
      <h1>Разовый импорт</h1>
      <div className="grid">
        <form
          className="block"
          onSubmit={async (e) => {
            e.preventDefault();
            if (!source || busy) return;
            wait(true);
            fail("");
            try {
              await api(
                "imports",
                {
                  source_id: source.id,
                  version: source.version,
                  mode,
                  count: mode === "latest" ? count : 100,
                  start: mode === "dates" ? start : null,
                  end: mode === "dates" ? end : null,
                },
                { headers: { "Idempotency-Key": token } },
              );
              location.hash = "queue";
            } catch (e) {
              fail((e as Error).message);
            } finally {
              wait(false);
            }
          }}
        >
          <Picker sources={data || []} onChange={select} />
          {data && !data.length && <a href="#sources">Добавить канал</a>}
          <label>
            Какие публикации читать
            <select value={mode} onChange={(e) => change(e.target.value)}>
              <option value="latest">Последние по количеству</option>
              <option value="dates">За период</option>
            </select>
          </label>
          {mode === "latest" ? (
            <label>
              Число публикаций
              <input
                required
                type="number"
                min={1}
                max={1000000}
                value={count}
                onChange={(e) => set(+e.target.value)}
              />
            </label>
          ) : (
            <div className="formgrid">
              <label>
                С
                <input
                  type="date"
                  required
                  value={start}
                  onChange={(e) => from(e.target.value)}
                />
              </label>
              <label>
                По включительно
                <input
                  type="date"
                  required
                  min={start}
                  value={end}
                  onChange={(e) => until(e.target.value)}
                />
              </label>
            </div>
          )}
          <small>
            Время Москвы. Альбом считается одной публикацией. Уже сохранённые
            записи учитываются один раз.
          </small>
          {(error || issue) && <p role="alert">{error || issue}</p>}
          <button
            className="primary"
            disabled={
              !source?.permissions.includes("archive") ||
              (!!source.valid_until &&
                Date.parse(source.valid_until) <= Date.now()) ||
              busy
            }
          >
            Запустить импорт
          </button>
        </form>
        <aside className="block">
          <h2>Перед запуском</h2>
          {source ? (
            <>
              <p className="note">
                {source.title} · ID {source.id} ·{" "}
                {mode === "latest" ? "Последние " + count : start + " — " + end}{" "}
                · МСК
              </p>
              <p>
                Правила № {source.version} · до {source.rules.daily} в сутки
              </p>
              {source.local_settings && (
                <p>
                  Текст и подписи ·{" "}
                  {source.effective.text === "pending"
                    ? "анализ моделью"
                    : "локальная разметка"}
                </p>
              )}
              {(!source.local_settings || source.rules.save_media) && (
                <p>
                  <b>Анализ моделями</b>
                  <br />
                  {flags
                    .map(
                      (k) =>
                        kinds[k] +
                        " " +
                        (analysisStatus[source.effective[k]] ?? "нет данных"),
                    )
                    .join(" · ")}
                </p>
              )}
              <p>
                {source.permissions.includes("media")
                  ? "Все разрешённые вложения"
                  : "Без сохранения вложений"}{" "}
                · общий лимит WarData
              </p>
              <p>
                Включить фразы · {source.rules.include.join(", ") || "любые"}
                <br />
                Исключить · {source.rules.exclude.join(", ") || "нет"}
              </p>
              <p>
                Типы ·{" "}
                {source.rules.kinds.map((k) => mediaTypes[k]).join(", ") ||
                  "все"}
                <br />
                Даты · {source.rules.since || "без начала"} —{" "}
                {source.rules.through || "без конца"}
                <br />
                Язык ·{" "}
                {source.rules.language === "all"
                  ? "любой"
                  : (source.rules.language === "ru"
                      ? "русский"
                      : "английский") +
                    " · неизвестный язык — " +
                    unknownAction[source.rules.unknown]}
                <br />
                Пересылки · {source.rules.forwards ? "да" : "нет"} ·{" "}
                {source.local_settings ? "Доп. обработка" : "Обогащение"}·{" "}
                {source.rules.enrich &&
                (!source.local_settings ||
                  source.rules.save_media ||
                  source.rules.send_openai)
                  ? "да"
                  : "нет"}
              </p>
              {!source.local_settings &&
                Object.values(source.effective).includes(
                  "blocked_by_grant",
                ) && (
                  <small>Для этого канала доступны не все виды анализа.</small>
                )}
              {source.valid_until && (
                <p>Доступ до {date(source.valid_until)}</p>
              )}
              {(!source.permissions.includes("archive") ||
                (!!source.valid_until &&
                  Date.parse(source.valid_until) <= Date.now())) && (
                <strong>
                  {source.local_settings
                    ? "Включите сбор в разделе «Источники»"
                    : "Архивирование для этого канала недоступно"}
                </strong>
              )}
            </>
          ) : (
            <p className="note">Найдите канал и подтвердите выбор из списка.</p>
          )}
          <p>
            История не меняет расписание новых постов. Повторы не создают копий.
          </p>
        </aside>
      </div>
    </>
  );
}
