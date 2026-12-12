import { useEffect, useState } from "react";
import { api, date, useGet, num } from "./api";
type Run = {
  id: number;
  title: string;
  status: string;
  version: number;
  mode: string;
  accepted: number;
  counts: Record<string, number>;
  reason?: string;
  available_at: string;
};
type Job = {
  id: number;
  kind: string;
  status: string;
  reason?: string;
  revision: number;
  age: number;
  fence: number;
  available_at: string;
};
const words: Record<string, string> = {
  pending: "Ожидание",
  paused: "Пауза",
  cancelled: "Отменено",
  running: "В работе",
  done: "Готово",
  failed: "Ошибка",
  ready: "Готово",
  new: "Новые",
  duplicate: "Повторы",
  edited: "Правки",
  live: "Опрос",
  latest: "Последние",
  dates: "За период",
  count: "Достигнуто N",
  head: "Проверено",
  exhausted: "История исчерпана",
  range: "Достигнута граница",
  daily_limit: "Суточный лимит",
  index: "Индексация",
  skipped_by_rule: "Отключено правилом",
  blocked_by_grant: "Нет допуска",
  flood_wait: "Пауза Telegram",
};
const label = (s: string) => words[s] || s;
export function Queue() {
  const [v, set] = useState(0),
    [error, fail] = useState(""),
    [status, filter] = useState("");
  useEffect(() => {
    const timer = setInterval(() => set((n) => n + 1), 5000);
    return () => clearInterval(timer);
  }, []);
  const runs = useGet<Run[]>("imports", v),
    jobs = useGet<Job[]>("jobs" + (status ? "?status=" + status : ""), v);
  async function action(run: Run, action: string) {
    try {
      await api("imports/" + run.id + "/actions", {
        action,
        version: run.version,
      });
      fail("");
      set((n) => n + 1);
    } catch (e) {
      fail((e as Error).message);
    }
  }
  return (
    <div className="stack">
      <div className="between">
        <h1>Очередь</h1>
        <a href="#import">Разовый импорт</a>
      </div>
      {(error || runs.error || jobs.error) && (
        <p role="alert">{error || runs.error || jobs.error}</p>
      )}
      <h2>Чтение каналов</h2>
      {runs.data?.length === 0 && <p>Заданий пока нет</p>}
      {runs.data?.map((r) => (
        <div className="item" key={r.id}>
          <div>
            <b>{r.title}</b>
            <small>
              № {r.id} · {label(r.mode)} · {label(r.status)}
            </small>
          </div>
          <div>
            Принято {r.accepted}
            <small>
              {Object.entries(r.counts)
                .map(([k, n]) => label(k) + " " + n)
                .join(" · ")}
            </small>
            {r.reason && (
              <small>
                {label(r.reason)}{" "}
                {r.status === "pending" && date(r.available_at)}
              </small>
            )}
          </div>
          <div className="row">
            {["pending", "paused", "failed"].includes(r.status) && (
              <>
                <button
                  onClick={() =>
                    action(r, r.status === "pending" ? "pause" : "resume")
                  }
                >
                  {r.status === "pending" ? "Пауза" : "Продолжить"}
                </button>
                <button onClick={() => action(r, "cancel")}>Отмена</button>
              </>
            )}
          </div>
        </div>
      ))}
      <div className="between">
        <h2>Обработка</h2>
        <select
          aria-label="Статус этапа"
          value={status}
          onChange={(e) => filter(e.target.value)}
        >
          <option value="">Все статусы</option>
          {[
            "pending",
            "running",
            "failed",
            "ready",
            "skipped_by_rule",
            "blocked_by_grant",
          ].map((x) => (
            <option key={x} value={x}>
              {label(x)}
            </option>
          ))}
        </select>
      </div>
      {jobs.data?.map((j) => (
        <div className="item" key={j.id}>
          <div>
            {label(j.kind)} · № {j.id}
            <small>
              Редакция {j.revision} · попыток {j.fence}
            </small>
          </div>
          <div>
            {label(j.status)} · {num(+j.age)} с
            <small>
              {j.reason} {j.status === "pending" && date(j.available_at)}
              {j.status === "reconcile" && (
                <button
                  onClick={() => {
                    if (
                      window.confirm(
                        "Проверьте оплату у провайдера. Разрешить повтор, который может тарифицироваться снова?",
                      )
                    )
                      api("jobs/" + j.id + "/reconcile", {
                        confirmed: true,
                      }).then(
                        () => set((n) => n + 1),
                        (e) => fail(e.message),
                      );
                  }}
                >
                  Сверить оплату
                </button>
              )}
              {["failed", "blocked"].includes(j.status) && (
                <button
                  onClick={() =>
                    api("jobs/" + j.id + "/retry", {}).then(
                      () => set((n) => n + 1),
                      (e) => fail(e.message),
                    )
                  }
                >
                  Повторить
                </button>
              )}
            </small>
          </div>
        </div>
      ))}
    </div>
  );
}
