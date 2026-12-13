import { useState } from "react";
import { api, useGet } from "./api";
const stages: Record<string, string> = {
  text: "Текст",
  photo: "Описание и OCR фото",
  video: "Выбранные кадры",
  audio: "Распознавание речи",
  image_index: "Индекс фото",
  embedding: "Смысловой поиск",
};
type Config = {
  id: number;
  stage: string;
  provider: string;
  model: string;
  config: { max_chars?: number; max_output?: number; timeout?: number };
};
type Settings = {
  key: boolean;
  encoder: boolean;
  models: Config[];
  daily_usd: string;
  spent: string;
  quality_approved: boolean;
  providers: Record<string, string[]>;
  prices: Record<string, number[]>;
};
type Term = {
  id: number;
  kind: string;
  canonical: string;
  aliases: string[];
  active: boolean;
};
function Row({
  model,
  settings,
  done,
}: {
  model: Config;
  settings: Settings;
  done: () => void;
}) {
  const [chosen, pick] = useState(model.model),
    [error, fail] = useState(""),
    [busy, wait] = useState(false);
  const local =
    model.stage === "image_index" ? "clip-vit-base-patch32" : "basic";
  const remote = chosen !== local;
  const prices = settings.prices[chosen];
  return (
    <details>
      <summary>
        {stages[model.stage]} · {model.model} · № {model.id}
      </summary>
      <form
        onSubmit={async (e) => {
          e.preventDefault();
          wait(true);
          fail("");
          const data = Object.fromEntries(new FormData(e.currentTarget));
          try {
            await api(
              "models",
              {
                model: chosen,
                stage: model.stage,
                provider: remote ? "openai" : "local",
                max_chars: +data.max_chars,
                max_output: +data.max_output,
                timeout: +data.timeout,
              },
              { method: "PUT" },
            );
            done();
          } catch (e) {
            fail((e as Error).message);
          } finally {
            wait(false);
          }
        }}
      >
        <label>
          Провайдер и модель
          <select value={chosen} onChange={(e) => pick(e.target.value)}>
            <option value={local}>
              Локально · {local === "basic" ? "базовый разбор" : local}
            </option>
            {settings.providers[model.stage].map((m) => (
              <option key={m} value={m}>
                OpenAI · {m}
              </option>
            ))}
          </select>
        </label>
        {prices && (
          <p>
            {model.stage === "audio"
              ? "$" + prices[0] + " за минуту"
              : "За миллион токенов · вход $" +
                prices[0] +
                " · выход $" +
                prices[1]}
          </p>
        )}
        <div className="formgrid">
          <label>
            Символов на входе
            <input
              type="number"
              name="max_chars"
              required
              min={512}
              max={16000}
              defaultValue={model.config.max_chars || 8000}
            />
          </label>
          <label>
            Токенов ответа
            <input
              type="number"
              name="max_output"
              required
              min={256}
              max={8000}
              defaultValue={model.config.max_output || 2200}
            />
          </label>
          <label>
            Тайм-аут, с
            <input
              type="number"
              name="timeout"
              required
              min={5}
              max={240}
              defaultValue={model.config.timeout || 60}
            />
          </label>
        </div>
        {error && <p role="alert">{error}</p>}
        {remote && (
          <small>
            Проверка отправит вымышленный пример в OpenAI. Стоимость войдёт в
            дневной бюджет.
          </small>
        )}
        <button disabled={busy || (remote && !settings.key)}>
          {busy ? "Проверяем…" : "Проверить и сохранить"}
        </button>
      </form>
    </details>
  );
}

function Dictionary() {
  const [v, set] = useState(0),
    [term, select] = useState<Term>(),
    [error, fail] = useState("");
  const { data } = useGet<Term[]>("lexicon", v);
  return (
    <details>
      <summary>Справочник имён, рубрик и синонимов</summary>
      <form
        key={v + ":" + term?.id}
        onSubmit={async (e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          try {
            await api("lexicon", {
              kind: f.get("kind"),
              canonical: f.get("canonical"),
              aliases: String(f.get("aliases"))
                .split(",")
                .map((x) => x.trim())
                .filter(Boolean),
              previous: term?.id,
              active: !f.has("remove"),
            });
            select(undefined);
            set((x) => x + 1);
            fail("");
          } catch (e) {
            fail((e as Error).message);
          }
        }}
      >
        <label>
          Поле
          <select name="kind" defaultValue={term?.kind}>
            <option value="terms">Термин</option>
            <option value="names">Имя</option>
            <option value="topics">Рубрика</option>
          </select>
        </label>
        <label>
          Основное название
          <input name="canonical" required defaultValue={term?.canonical} />
        </label>
        <label>
          Варианты через запятую
          <input name="aliases" defaultValue={term?.aliases.join(", ")} />
        </label>
        {term && (
          <label className="check">
            <input type="checkbox" name="remove" />
            Отключить связь
          </label>
        )}
        <button>Сохранить запись</button>{" "}
        {term && (
          <button type="button" onClick={() => select(undefined)}>
            Отмена
          </button>
        )}
      </form>
      {error && <p role="alert">{error}</p>}
      {data?.map((t) =>
        t.active ? (
          <button className="entry" key={t.id} onClick={() => select(t)}>
            {t.canonical} · {t.aliases.join(", ")}
          </button>
        ) : (
          <small key={t.id}>
            Старая версия · {t.canonical} · {t.aliases.join(", ")}
          </small>
        ),
      )}
    </details>
  );
}

export function Models() {
  const [v, set] = useState(0),
    [error, fail] = useState("");
  const { data: info, error: issue } = useGet<Settings>("models", v);
  function done() {
    set((t) => t + 1);
  }
  async function update(url: string, body: unknown) {
    try {
      await api("models/" + url, body, { method: "PUT" });
      done();
      fail("");
    } catch (e) {
      fail((e as Error).message);
    }
  }
  return (
    <>
      <h1>Модели и справочники</h1>
      {(error || issue) && <p role="alert">{error || issue}</p>}
      {info && (
        <div className="grid">
          <section className="block">
            <h2>Разбор публикаций</h2>
            <p className="note">
              Настройки действуют на новые задания. Переобработка доступна в
              карточке публикации. Правила канала и права на передачу данных
              проверяются отдельно.
            </p>
            <div>
              {info.models.map((m) => (
                <Row key={m.id} model={m} settings={info} done={done} />
              ))}
            </div>
            <Dictionary />
          </section>
          <aside className="block">
            <h2>Лимиты и доступ</h2>
            <p>
              Ключ OpenAI · {info.key ? "настроен" : "не настроен"}
              <br />
              Энкодер CLIP · {info.encoder ? "установлен" : "не установлен"}
            </p>
            <p>
              Расходы и резервы сегодня · ${" "}
              {(+info.spent).toLocaleString("ru-RU", {
                maximumFractionDigits: 9,
              })}
            </p>
            <p>
              Осталось на сегодня · ${" "}
              {Math.max(0, +info.daily_usd - +info.spent).toLocaleString(
                "ru-RU",
                { maximumFractionDigits: 6 },
              )}{" "}
              из $ {+info.daily_usd}
            </p>
            <small>
              Общий лимит WarData обновляется в полночь по Москве. При нехватке
              средств тексты остаются в локальном поиске.
            </small>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                update("budget", {
                  daily_usd: Number(
                    new FormData(e.currentTarget).get("budget"),
                  ),
                });
              }}
            >
              <label>
                Дневной бюджет в долларах
                <input
                  type="number"
                  min={0}
                  step=".01"
                  key={info.daily_usd}
                  name="budget"
                  defaultValue={info.daily_usd}
                  required
                />
              </label>
              <button>Сохранить бюджет</button>
            </form>
            <details>
              <summary>Качество сжатия</summary>
              <p>
                WebP с SSIM от 0,98 и HEVC с VMAF от 95. Экономия не менее 15%.
                Перед утверждением проверьте читаемость мелких деталей на своих
                тестовых материалах. Оригинал можно закрепить.
              </p>
              <p>
                {info.quality_approved
                  ? "Замена разрешена"
                  : "Только оценка, оригиналы сохраняются"}
              </p>
              <button
                onClick={() =>
                  update("quality", { approved: !info.quality_approved })
                }
              >
                {info.quality_approved
                  ? "Отключить замену и очистку"
                  : "Утвердить профиль и разрешить замену"}
              </button>
            </details>
          </aside>
        </div>
      )}
    </>
  );
}

type Fields = {
  names: string[];
  terms: string[];
  topics: string[];
  dates: { raw: string }[];
  events: { label: string; modality: string }[];
  ocr: { text: string }[];
  description: { text: string }[];
  transcript: { text: string }[];
};
export type Enriched = {
  fields: Partial<Fields>;
  revision: number;
  steps: { id: number; stage?: string; status: string; reason: string }[];
};
export function Layers({
  post,
  admin,
  refresh,
}: {
  post: Enriched;
  admin: boolean;
  refresh: () => void;
}) {
  const [error, fail] = useState("");
  async function send(path: string, body: unknown) {
    try {
      await api("revisions/" + post.revision + "/" + path, body);
      fail("");
      refresh();
    } catch (e) {
      fail((e as Error).message);
    }
  }
  const f = post.fields;
  return (
    <>
      <dl>
        {(["names", "topics", "terms"] as const).map((key) =>
          f[key]?.length ? (
            <div className="field" key={key}>
              <dt>
                {{ names: "Имена", topics: "Рубрики", terms: "Слова" }[key]}
              </dt>
              <dd>{f[key]?.join(", ")}</dd>
            </div>
          ) : null,
        )}
      </dl>
      {f.dates?.map((d, i) => (
        <small key={i}>{d.raw}</small>
      ))}
      {f.events?.map((d, i) => (
        <p key={i}>
          {d.label} · {d.modality}
        </p>
      ))}
      {(["ocr", "description", "transcript"] as const).map((key) =>
        f[key]?.length ? (
          <details key={key}>
            <summary>
              {
                {
                  ocr: "Текст на изображении",
                  description: "Описание",
                  transcript: "Речь",
                }[key]
              }
            </summary>
            {f[key]?.map((x, i) => (
              <p key={i}>{x.text}</p>
            ))}
          </details>
        ) : null,
      )}
      <details>
        <summary>Этапы обработки</summary>
        {post.steps.map((s) => (
          <p key={s.id}>
            {stages[s.stage || ""] || s.stage || "Индекс"} · {s.status}{" "}
            {s.reason}
          </p>
        ))}
        <button onClick={refresh}>Обновить</button>
        {admin && (
          <button onClick={() => send("reprocess", {})}>
            Переобработать по текущим правилам
          </button>
        )}
      </details>
      {admin && (
        <details>
          <summary>Исправить разметку</summary>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              send(
                "correct",
                Object.fromEntries(new FormData(e.currentTarget)),
              );
            }}
          >
            <label>
              Поле
              <select name="field">
                <option value="names">Имя</option>
                <option value="topics">Рубрика</option>
                <option value="terms">Термин</option>
              </select>
            </label>
            <label>
              Заменить
              <input name="value" />
            </label>
            <label>
              Новое значение
              <input name="replacement" />
            </label>
            <button>Применить поправку</button>
          </form>
        </details>
      )}
      {error && <p role="alert">{error}</p>}
    </>
  );
}
