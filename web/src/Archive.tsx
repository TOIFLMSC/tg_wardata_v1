import { useEffect, useState } from "react";
import { api, date, useGet } from "./api";

import { Attachment, type Asset } from "./Attachment";
import { Layers, type Enriched } from "./Models";
export type Post = Enriched & {
  assets: Asset[];
  url?: string;
  matched?: { field: string; via: string }[];
  ms?: number;
  asset_id?: number;
  projection_version?: number;
  id: number;
  revision: number;
  title: string;
  body: string;
  origin: string;
  published_at: string;
  removed_at?: string;
  parts: { id: number }[];
};
function Detail({
  hit,
  back,
  similar,
  admin,
}: {
  admin: boolean;
  hit: Post;
  back: () => void;
  similar: (id: number) => void;
}) {
  const [v, set] = useState(0);
  const { data: post, error } = useGet<Post>(
    "posts/" +
      hit.id +
      "?revision=" +
      hit.revision +
      (hit.projection_version ? "&projection=" + hit.projection_version : ""),
    v,
  );
  return (
    <article id="post">
      <button className="back" onClick={back}>
        ← К результатам
      </button>
      {error && <p role="alert">{error}</p>}
      {!post && !error && <p role="status">Загружаем публикацию…</p>}
      {post && (
        <>
          <small>
            {date(post.published_at)} ·{" "}
            {post.origin === "synthetic" ? "Пример" : post.origin}
          </small>
          <h2>{post.title}</h2>
          {post.removed_at && (
            <p className="note">Удалено в источнике {date(post.removed_at)}</p>
          )}
          {hit.url && !post.removed_at && (
            <a target="_blank" rel="noreferrer" href={hit.url}>
              В Telegram ↗
            </a>
          )}
          <p className="copy">{post.body}</p>
          {post.assets.map((item) => (
            <Attachment
              key={item.id}
              item={item}
              admin={admin}
              similar={similar}
              ms={hit.asset_id === item.id ? hit.ms : undefined}
            />
          ))}
          <Layers
            post={post}
            admin={admin && !hit.projection_version}
            refresh={() => set((t) => t + 1)}
          />
          <dl>
            <dt>Публикация</dt>
            <dd>№ {post.id}</dd>
            <dt>Редакция</dt>
            <dd>№ {post.revision}</dd>
            <dt>Частей</dt>
            <dd>{post.parts.length}</dd>
          </dl>
        </>
      )}
    </article>
  );
}

const fields: Record<string, string> = {
  body: "Текст",
  caption: "Подпись",
  names: "Имена",
  terms: "Ключевые слова",
  topics: "Рубрики",
  events: "События",
  dates: "Даты",
  description: "Описание",
  ocr: "Текст в кадре",
  transcript: "Речь",
  photo: "Изображение",
};
const methods: Record<string, string> = {
  exact: "Точная фраза",
  token: "Слово",
  prefix: "Начало слова",
  alias: "Синоним",
  typo: "Опечатка",
  transliteration: "Транслитерация",
  morphology: "Словоформа",
  semantic: "По смыслу",
  sha256: "Тот же файл",
  phash: "Близкая копия",
  clip: "Похожий сюжет",
  color: "Похожие цвета",
};
type Batch = {
  id: string;
  state: string;
  counts: { scope: number; yes: number; uncertain: number; error: number };
  next_cursor?: string;
  stream: string;
  items: (Post & { post_id: number; source: string; excerpt: string })[];
};
type Result = { hits: Post[]; degraded?: string[]; batch?: Batch };
type RequestSpec = { path: string; data?: unknown; key?: string };
async function retrieve(q: RequestSpec): Promise<Result> {
  let path = q.path;
  if (path === "selections") {
    const run = await api<Batch>(path, q.data, {
      headers: { "Idempotency-Key": q.key! },
    });
    path += "/" + run.id + "/items";
  } else if (!path.startsWith("selections/")) return api<Result>(path, q.data);
  const batch = await api<Batch>(path);
  return {
    batch,
    hits: batch.items.map((p) => ({
      ...p,
      id: p.post_id,
      title: p.source,
      body: p.excerpt,
    })),
  };
}
export function Archive({ admin }: { admin: boolean }) {
  const [query, search] = useState<RequestSpec>({ path: "search", data: {} });
  const [result, show] = useState<Result>(),
    [selected, select] = useState<Post>(),
    [error, fail] = useState("");
  const { data: sources } =
    useGet<{ id: number; handle?: string; title: string }[]>("catalog");
  useEffect(() => {
    let stale = false;
    show(undefined);
    select(undefined);
    fail("");
    retrieve(query).then(
      (r) => {
        if (!stale) show(r);
      },
      (e) => {
        if (!stale) fail(e.message);
      },
    );
    return () => {
      stale = true;
    };
  }, [query]);
  function similar(sample: File | number) {
    const data = new FormData();
    if (typeof sample === "number") data.set("asset_id", String(sample));
    else data.set("sample", sample);
    search({ path: "similar", data });
  }
  function submit(form: HTMLFormElement) {
    const f = new FormData(form);
    const val = (name: string) => String(f.get(name) || "").trim();
    const list = (key: string) => (val(key) ? [val(key)] : []);
    const first = val("from") || val("end"),
      last = val("end") || first;
    if (last < first) {
      fail("Конец периода раньше начала");
      return;
    }
    const dates = first
      ? [
          {
            from: first,
            until: new Date(Date.parse(last) + 86400000)
              .toISOString()
              .slice(0, 10),
          },
        ]
      : [];
    const full = val("view") === "all";
    const data = {
      scope: {
        dates,
        date_field: val("date_field"),
        source_ids: list("source").map(Number),
        languages: list("language"),
        media_types: list("media"),
        topic_ids: list("topic"),
        processing_state: list("status"),
      },
      match: {
        text: val("text"),
        kind: val("kind"),
        operator: val("operator"),
        exclude: list("exclude"),
        ...(val("field") ? { fields: list("field") } : {}),
      },
      limit: val("view") === "one" ? 1 : 30,
      sort:
        full && val("sort") === "relevance" ? "published_desc" : val("sort"),
      page_size: 30,
    };
    search({
      path: full ? "selections" : "search",
      data,
      key: crypto.randomUUID(),
    });
  }
  const { hits, batch } = result || {};
  const hit = selected || hits?.[0];
  function page(stream: string, cursor = "") {
    search({
      path:
        "selections/" +
        batch!.id +
        "/items?stream=" +
        stream +
        "&cursor=" +
        encodeURIComponent(cursor),
    });
  }
  return (
    <section className={selected ? "reading" : ""}>
      <div className="heading">
        <h1>Архив</h1>
        <form
          id="lookup"
          className="search"
          onSubmit={(e) => {
            e.preventDefault();
            submit(e.currentTarget);
          }}
        >
          <input
            aria-label="Поиск по тексту"
            name="text"
            type="search"
            placeholder="Слово или фраза"
          />
          <button className="primary">Найти</button>
        </form>
      </div>
      <details className="archive-filters">
        <summary>Фильтры и поиск по фото</summary>
        <div className="plots">
          <label>
            Канал
            <select form="lookup" name="source">
              <option value="">Все доступные</option>
              {sources?.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.title} · {s.handle ? "@" + s.handle : s.id}
                </option>
              ))}
            </select>
          </label>
          <label>
            Поле
            <select form="lookup" name="field">
              <option value="">Все поля</option>
              {Object.entries(fields)
                .filter(([k]) => k !== "photo")
                .map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
            </select>
          </label>
          <label>
            Совпадение
            <select form="lookup" name="kind">
              <option value="lexical">Словоформы, синонимы и опечатки</option>
              <option value="exact">Точная фраза</option>
              {admin && (
                <option value="contextual">
                  По смыслу · передать запрос OpenAI
                </option>
              )}
            </select>
          </label>
          <label>
            Дата
            <select form="lookup" name="date_field">
              <option value="published">Публикации</option>
              <option value="event">События</option>
              <option value="mentioned">Упоминания</option>
            </select>
          </label>
          <label>
            С какого дня · МСК
            <input form="lookup" name="from" type="date" />
          </label>
          <label>
            По какой день включительно
            <input form="lookup" name="end" type="date" />
          </label>
          <label>
            Вложение
            <select form="lookup" name="media">
              <option value="">Любое</option>
              <option value="photo">Фото</option>
              <option value="video">Видео</option>
              <option value="audio">Аудио</option>
            </select>
          </label>
          <label>
            Язык
            <select form="lookup" name="language">
              <option value="">Любой</option>
              <option value="ru">Русский</option>
              <option value="en">Английский</option>
            </select>
          </label>
          <label>
            Рубрика
            <input form="lookup" name="topic" />
          </label>
          <label>
            Условие
            <select form="lookup" name="operator">
              <option value="all">Все слова</option>
              <option value="any">Любое слово</option>
            </select>
          </label>
          <label>
            Исключить фразу
            <input form="lookup" name="exclude" />
          </label>
          <label>
            Состояние задания
            <select form="lookup" name="status">
              <option value="">Любое</option>
              <option value="pending">Ожидает</option>
              <option value="running">В работе</option>
              <option value="failed">Ошибка</option>
              <option value="skipped_by_rule">Отключено</option>
            </select>
          </label>
          <label>
            Выдача
            <select form="lookup" name="view">
              <option value="list">Первые 30</option>
              <option value="one">Первый результат</option>
              <option value="all">Все по времени · снимок на сутки</option>
            </select>
          </label>
          <label>
            Порядок
            <select form="lookup" name="sort">
              <option value="relevance">
                По релевантности · в снимке новые первыми
              </option>
              <option value="published_desc">Сначала новые</option>
              <option value="published_asc">Сначала старые</option>
            </select>
          </label>
          <label>
            Фото для сравнения · до 12 МБ
            <input
              type="file"
              accept="image/*"
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) similar(file);
                e.target.value = "";
              }}
            />
          </label>
        </div>
        <div className="row">
          <button form="lookup" className="primary">
            Применить
          </button>
          <button
            type="reset"
            form="lookup"
            onClick={() => search({ path: "search", data: {} })}
          >
            Сбросить
          </button>
        </div>
      </details>
      {error && <p role="alert">{error}</p>}
      {!!result?.degraded?.length && (
        <p className="note">
          {result.degraded.includes("encoder")
            ? "Энкодер недоступен. Сравнение по хешам и цветам."
            : "Охват неполный. Показаны доступные совпадения."}
        </p>
      )}
      {batch && (
        <div className="note">
          {batch.state === "partial" ? "Неполный охват" : "Архив проверен"} ·
          Всего {batch.counts.scope} · Совпало {batch.counts.yes} · Неясно{" "}
          {batch.counts.uncertain} · Ошибок {batch.counts.error}
          {!!batch.counts.uncertain && (
            <button
              onClick={() => page(batch.stream === "yes" ? "uncertain" : "yes")}
            >
              {batch.stream === "yes" ? "Неясные" : "Совпадения"}
            </button>
          )}
        </div>
      )}
      <div className={"shelf" + (selected ? " detail" : "")}>
        <div className="list">
          <div className="listhead" role="status">
            {hits
              ? hits.length
                ? "Показано публикаций · " + hits.length
                : "Совпадений нет"
              : error
                ? ""
                : "Ищем…"}
          </div>
          {hits?.map((p) => (
            <button
              type="button"
              className="entry"
              key={p.id}
              aria-current={hit?.id === p.id ? "true" : undefined}
              onClick={() => select(p)}
            >
              <small>{date(p.published_at)}</small>
              <b>{p.title}</b>
              <p>{p.body.slice(0, 200) || "Вложение"}</p>
              <small>
                {[
                  ...new Set(
                    p.matched?.map(
                      (m) => fields[m.field] + " · " + methods[m.via],
                    ),
                  ),
                ].join(", ")}
                {p.ms != null ? " · " + p.ms / 1000 + " с" : ""}
              </small>
            </button>
          ))}
          {batch?.next_cursor && (
            <button onClick={() => page(batch.stream, batch.next_cursor)}>
              Следующая страница
            </button>
          )}
        </div>
        {hit && (
          <Detail
            key={hit.id}
            admin={admin}
            hit={hit}
            similar={similar}
            back={() => select(undefined)}
          />
        )}
      </div>
    </section>
  );
}
