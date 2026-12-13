import { useLayoutEffect, useEffect, useRef, useState } from "react";
import { TextAnalysis } from "./TextAnalysis";
import { api } from "./api";
import type { Flags } from "./Sources";
import "./channels.css";

type Channel = {
  external_id: string;
  title: string;
  handle: string;
  avatar?: string;
  folders: string[];
  added: boolean;
};
type List = {
  version: string;
  items: Channel[];
  folders: { id: string; title: string }[];
  folders_unavailable: boolean;
};
type Selection = { added: number[]; skipped: number };
const limit = 200;

function Avatar({ channel }: { channel: Channel }) {
  const initials = channel.title
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((w) => Array.from(w)[0])
    .join("")
    .toUpperCase();
  return (
    <span
      aria-hidden="true"
      className="channel-avatar"
      data-tone={Number(channel.external_id.slice(-6)) % 3}
    >
      {initials}
      {channel.avatar && (
        <img
          alt=""
          loading="lazy"
          src={channel.avatar}
          onError={(e) => (e.currentTarget.hidden = true)}
        />
      )}
    </span>
  );
}

function Folders({
  pending,
  list,
  active,
  select,
  chosen,
  toggle,
}: {
  pending: boolean;
  list: List;
  active: string;
  select: (id: string) => void;
  chosen: Set<string>;
  toggle: (ids: string[]) => void;
}) {
  const strip = useRef<HTMLDivElement>(null);
  const [edges, setEdges] = useState({ left: false, right: false });
  useEffect(() => {
    const el = strip.current!;
    function sync() {
      setEdges({
        left: el.scrollLeft > 1,
        right: el.scrollWidth - el.scrollLeft > el.clientWidth + 1,
      });
    }
    const observer = new ResizeObserver(sync);
    observer.observe(el);
    el.addEventListener("scroll", sync);
    return () => {
      observer.disconnect();
      el.removeEventListener("scroll", sync);
    };
  }, [list, chosen]);
  function move(direction: number) {
    const el = strip.current!;
    el.scrollBy({ left: direction * el.clientWidth * 0.8 });
  }
  return (
    <div className="folder-bar">
      <div
        className="folder-strip"
        ref={strip}
        role="group"
        aria-label="Папки Telegram"
      >
        {[{ id: "", title: "Все" }, ...list.folders].map(({ id, title }) => {
          const members = list.items.filter(
            (c) => !id || c.folders.includes(id),
          );
          const ids = members.filter((c) => !c.added).map((c) => c.external_id);
          const n = ids.filter((k) => chosen.has(k)).length;
          return (
            <div
              key={id}
              onFocus={(e) =>
                e.currentTarget.scrollIntoView({
                  block: "nearest",
                  inline: "nearest",
                })
              }
              className={active === id ? "folder current" : "folder"}
            >
              <button
                aria-label={`${title} · всего ${members.length}, выбрано ${n}, доступно ${ids.length}`}
                title={`Доступно для добавления: ${ids.length} из ${members.length}`}
                aria-pressed={active === id}
                onClick={() => select(id)}
              >
                {title}{" "}
                <span aria-hidden="true">
                  {!id ? members.length : n ? n + "/" + ids.length : ids.length}
                </span>
              </button>
              {id && (
                <label>
                  <input
                    type="checkbox"
                    aria-label={`Все доступные каналы папки «${title}»`}
                    disabled={pending || !ids.length}
                    checked={!!n && n === ids.length}
                    ref={(el) => {
                      if (el) el.indeterminate = n > 0 && n < ids.length;
                    }}
                    onChange={() => toggle(ids)}
                  />
                </label>
              )}
            </div>
          );
        })}
      </div>
      {(edges.left || edges.right) && (
        <>
          <button
            disabled={!edges.left}
            onClick={() => move(-1)}
            aria-label="Прокрутить папки влево"
          >
            ‹
          </button>
          <button
            disabled={!edges.right}
            onClick={() => move(1)}
            aria-label="Прокрутить папки вправо"
          >
            ›
          </button>
        </>
      )}
    </div>
  );
}

export function ChannelPicker({
  draft,
  draftMedia,
  draftText,
  close,
  manual,
  complete,
  analysis,
  change,
}: {
  close: () => void;
  manual: (chosen: string[], media: boolean, text: boolean) => void;
  draftMedia: boolean;
  draftText: boolean;
  draft: string[];
  complete: (result: Selection) => void;
  analysis: Flags;
  change: (f: Flags) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const grid = useRef<HTMLDivElement>(null);
  const [list, setList] = useState<List>();
  const [attempt, refresh] = useState(0);
  const [error, fail] = useState("");
  const [textAnalysis, setTextAnalysis] = useState(draftText);
  const [saveMedia, setMedia] = useState(draftMedia);
  const [pending, save] = useState(false);
  const [folder, setFolder] = useState("");
  const [text, query] = useState("");
  const [picked, pick] = useState(() => new Set(draft));
  const [visible, show] = useState(80);
  useLayoutEffect(() => {
    const el = dialog.current!;
    el.showModal();
    return () => el.close();
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    let timer: number;
    const deadline = Date.now() + 110_000;
    async function load(force = false) {
      try {
        const data = await api<List | { loading: true }>(
          "telegram/catalog",
          { refresh: force },
          { signal: controller.signal },
        );
        if (controller.signal.aborted) return;
        if ("loading" in data) {
          if (Date.now() > deadline)
            throw new Error(
              "Список загружается слишком долго. Обновите его ещё раз.",
            );
          timer = window.setTimeout(() => load(), 850);
          return;
        }
        setList(data);
        pick(
          (prev) =>
            new Set(
              data.items
                .filter((c) => !c.added && prev.has(c.external_id))
                .map((c) => c.external_id),
            ),
        );
        setFolder((prev) =>
          data.folders.some((f) => f.id === prev) ? prev : "",
        );
        search.current?.focus();
      } catch (e) {
        if (!controller.signal.aborted) fail((e as Error).message);
      }
    }
    void load(attempt > 0);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [attempt]);
  function reset() {
    grid.current?.scrollTo(0, 0);
    show(80);
  }
  function toggle(ids: string[]) {
    if (pending) return;
    const next = new Set(picked);
    const remove = ids.every((id) => next.has(id));
    for (const id of ids)
      if (remove) next.delete(id);
      else next.add(id);
    if (next.size > limit) {
      fail(
        "За один раз можно добавить до 200 каналов. Выберите меньше каналов.",
      );
      return;
    }
    fail("");
    pick(next);
  }
  const term = text
    .trim()
    .toLowerCase()
    .replace(/^https?:\/\/t\.me\//, "@")
    .replace(/\/$/, "");
  const items = list?.items || [];
  const matches = items.filter(
    (c) =>
      (!folder || c.folders.includes(folder)) &&
      (c.title + " @" + c.handle).toLowerCase().includes(term),
  );
  const chosen = items.filter((c) => picked.has(c.external_id));
  async function submit() {
    if (!list || pending || !chosen.length) return;
    save(true);
    fail("");
    try {
      complete(
        await api<Selection>("telegram/catalog/add", {
          version: list.version,
          ids: chosen.map((c) => c.external_id),
          media_analysis: analysis,
          start: true,
          text_analysis: textAnalysis,
          save_media: saveMedia,
        }),
      );
    } catch (e) {
      fail((e as Error).message);
      save(false);
    }
  }
  return (
    <dialog
      className="channel-picker"
      ref={dialog}
      aria-labelledby="catalog-title"
      onCancel={(e) => {
        e.preventDefault();
        if (!pending) close();
      }}
    >
      <div className="picker-heading">
        <h2 id="catalog-title">Каналы Telegram</h2>
        <button aria-label="Закрыть" onClick={close} disabled={pending}>
          ×
        </button>
      </div>
      <div className="catalog-tools">
        <input
          type="search"
          aria-label="Поиск каналов"
          placeholder="Название или @имя"
          value={text}
          ref={search}
          onChange={(e) => {
            query(e.target.value);
            reset();
          }}
        />
        <button
          disabled={pending || (!list && !error)}
          onClick={() => {
            fail("");
            setList(undefined);
            refresh((n) => n + 1);
            reset();
          }}
        >
          Обновить
        </button>
        <button
          disabled={pending}
          onClick={() => manual([...picked], saveMedia, textAnalysis)}
        >
          По ссылке
        </button>
      </div>
      {list && (
        <Folders
          pending={pending}
          list={list}
          active={folder}
          select={(id) => {
            setFolder(id);
            query("");
            reset();
          }}
          chosen={picked}
          toggle={toggle}
        />
      )}
      {list?.folders_unavailable && (
        <small role="status">
          Telegram не вернул папки. Показаны все доступные каналы.
        </small>
      )}
      {error && <p role="alert">{error}</p>}
      {!list && !error && (
        <p role="status">Загружаем публичные каналы и папки из Telegram…</p>
      )}
      {list && (
        <>
          <div className="channel-scroll" ref={grid}>
            <div
              className="channel-grid"
              role="group"
              aria-label="Публичные каналы"
            >
              {matches.slice(0, visible).map((c) => (
                <button
                  key={c.external_id}
                  className="channel-tile"
                  disabled={pending || c.added}
                  aria-pressed={picked.has(c.external_id)}
                  onClick={(e) => {
                    const target = e.currentTarget;
                    toggle([c.external_id]);
                    requestAnimationFrame(() =>
                      target.scrollIntoView({ block: "nearest" }),
                    );
                  }}
                >
                  <Avatar channel={c} />
                  <span>{c.title}</span>
                  <small>@{c.handle}</small>
                  {c.added && <small>Уже добавлен</small>}
                </button>
              ))}
            </div>
            {!matches.length && (
              <p role="status">
                {items.length
                  ? "Ничего не найдено. Измените запрос или выберите другую папку."
                  : "В подписках нет доступных публичных каналов. Можно добавить канал по ссылке."}
              </p>
            )}
            {visible < matches.length && (
              <button onClick={() => show((n) => n + 80)}>
                Показать ещё · осталось {matches.length - visible}
              </button>
            )}
          </div>
          <div className="catalog-summary">
            <strong role="status">
              Выбрано {chosen.length} · лимит {limit}
            </strong>
            {chosen.length > 0 ? (
              <button
                onClick={() => {
                  pick(new Set());
                  fail("");
                }}
                disabled={pending}
              >
                Снять выбор
              </button>
            ) : (
              <small>Найдено каналов: {matches.length}</small>
            )}
          </div>
          {chosen.length > 0 && (
            <div className="chosen" role="group" aria-label="Выбранные каналы">
              {chosen.map((c) => (
                <button
                  disabled={pending}
                  key={c.external_id}
                  aria-label={`Убрать ${c.title} @${c.handle}`}
                  onClick={() => toggle([c.external_id])}
                >
                  <Avatar channel={c} />
                  <span>
                    {c.title}
                    <small>@{c.handle}</small>
                  </span>{" "}
                  ×
                </button>
              ))}
            </div>
          )}
          <div className="catalog-actions">
            <fieldset disabled={pending}>
              <legend>Сбор публикаций</legend>
              <TextAnalysis
                enabled={textAnalysis}
                change={setTextAnalysis}
                compact
              />
              <label>
                <input
                  type="checkbox"
                  checked={saveMedia}
                  onChange={(e) => setMedia(e.target.checked)}
                />
                Сохранять вложения
              </label>
            </fieldset>
            {saveMedia && (
              <fieldset disabled={pending}>
                <legend>Анализ моделями</legend>
                {(["photo", "video", "audio"] as const).map((key, i) => (
                  <label key={key}>
                    <input
                      type="checkbox"
                      checked={analysis[key]}
                      onChange={(e) =>
                        change({ ...analysis, [key]: e.target.checked })
                      }
                    />
                    {["Фото", "Видео", "Аудио"][i]}
                  </label>
                ))}
              </fieldset>
            )}
            <button
              disabled={!chosen.length || pending}
              className="primary"
              aria-describedby="catalog-collection"
              onClick={submit}
            >
              {pending
                ? "Добавляем…"
                : "Добавить выбранные" +
                  (chosen.length ? " · " + chosen.length : "")}
            </button>
          </div>
          <small id="catalog-collection">
            После добавления начнём собирать{" "}
            {saveMedia ? "тексты и вложения" : "только тексты и подписи"}.
            Правила каждого канала можно изменить в его карточке.
          </small>
        </>
      )}
    </dialog>
  );
}
