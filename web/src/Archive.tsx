import { useEffect, useState } from "react";
import { api, date, useGet } from "./api";

import { Attachment, type Asset } from "./Attachment";
import { Layers, type Enriched } from "./Models";
export type Post = Enriched & {
  assets: Asset[];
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
  admin,
}: {
  admin: boolean;
  hit: Post;
  back: () => void;
}) {
  const [v, set] = useState(0);
  const { data: post, error } = useGet<Post>(
    "posts/" + hit.id + "?revision=" + hit.revision,
    v,
  );
  return (
    <article id="post">
      <button className="back" onClick={back}>
        ← К результатам
      </button>
      {error && <p role="alert">{error}</p>}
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
          <p className="copy">{post.body}</p>
          {post.assets.map((item) => (
            <Attachment key={item.id} item={item} admin={admin} />
          ))}
          <Layers post={post} admin={admin} refresh={() => set((t) => t + 1)} />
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

export function Archive({ admin }: { admin: boolean }) {
  const [text, type] = useState(""),
    [query, search] = useState({ text: "" });
  const [hits, show] = useState<Post[]>(),
    [selected, select] = useState<Post>();
  const [error, fail] = useState("");
  useEffect(() => {
    let stale = false;
    show(undefined);
    select(undefined);
    fail("");
    api<{ hits: Post[] }>("search", query).then(
      (r) => {
        if (!stale) show(r.hits);
      },
      (e) => {
        if (!stale) fail(e.message);
      },
    );
    return () => {
      stale = true;
    };
  }, [query]);
  const hit = selected || hits?.[0];
  return (
    <section className={selected ? "reading" : ""}>
      <div className="heading">
        <h1>Архив</h1>
        <form
          className="search"
          onSubmit={(e) => {
            e.preventDefault();
            search({ text });
          }}
        >
          <input
            aria-label="Поиск по тексту"
            type="search"
            placeholder="Слово или фраза"
            value={text}
            onChange={(e) => type(e.target.value)}
          />
          <button className="primary">Найти</button>
        </form>
      </div>
      {error && <p role="alert">{error}</p>}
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
            </button>
          ))}
        </div>
        {hit && (
          <Detail admin={admin} hit={hit} back={() => select(undefined)} />
        )}
      </div>
    </section>
  );
}
