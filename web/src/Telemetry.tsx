import { useEffect, useState } from "react";
import { date, num, useGet } from "./api";

type Point = {
  samples: number;
  expected: number;
  at: string;
  values: Record<string, number> | null;
};
type Metric = [string, string, string, number?];
const metrics: Metric[] = [
  ["arrivals", "Новые посты", ""],
  ["history", "Из истории", ""],
  ["edits", "Правки", ""],
  ["removals", "Удалены у источника", ""],
  ["albums", "Альбомы", ""],
  ["duplicates", "Повторы", ""],
  ["skipped", "Пропущены", ""],
  ["completed", "Первичная обработка", ""],
  ["reprocessed", "Повторная обработка", ""],
  ["p50", "На пост · медиана", "с"],
  ["p95", "На пост · p95", "с"],
  ["calls", "Вызовы моделей", ""],
  ["model_errors", "Ошибки моделей", ""],
  ["tokens_in", "Входные токены", ""],
  ["tokens_out", "Выходные токены", ""],
  ["cached", "Из кэша", ""],
  ["images", "Изображения", ""],
  ["seconds", "Речь", "с"],
  ["usd", "Расходы", "USD"],
  ["unpriced", "Стоимость неизвестна", ""],
  ["model_p95", "Вызов модели · p95", "с"],
  ["used", "WarData", "ГБ", 1e9],
  ["disk_free", "Свободно на диске", "ГБ", 1e9],
  ["reserved", "Резервы", "МБ", 1e6],
  ["cpu", "Процессор", "%"],
  ["ram", "Оперативная память", "ГБ", 1e9],
  ["capacity", "Всего памяти", "ГБ", 1e9],
  ["process", "Процесс API", "МБ", 1e6],
  ["database", "База данных", "МБ", 1e6],
  ["indexes", "Индексы", "МБ", 1e6],
  ["connections", "Подключения", ""],
  ["blocked", "Ожидают блокировки", ""],
  ["pending", "В очереди", ""],
  ["running", "В работе", ""],
  ["age", "Возраст очереди", "с"],
  ["read_bytes_rate", "Чтение дисков ПК", "МБ/с", 1e6],
  ["write_bytes_rate", "Запись на диски ПК", "МБ/с", 1e6],
  ["files", "Медиа", "ГБ", 1e9],
  ["pinned", "Закреплено", ""],
  ["evicted", "Осталось превью", ""],
  ["failed", "Ошибки заданий", ""],
  ["blocked_jobs", "Заблокировано", ""],
  ["retries", "Повторы за час", ""],
  ["queries", "Запросы", ""],
  ["empty_results", "Пустые выдачи", ""],
  ["partial", "Неполный охват", ""],
  ["search_errors", "Ошибки поиска", ""],
  ["search50", "Поиск · медиана", "мс"],
  ["search95", "Поиск · p95", "мс"],
  ["search99", "Поиск · p99", "мс"],
  ["index95", "Индексация · p95", "с"],
  ["selections", "Выборки", ""],
  ["pages", "Страницы", ""],
  ["page_ms", "Страница · p95", "мс"],
  ["confirmed", "Подтверждено за час", ""],
  ["unconfirmed", "Ожидают подтверждения", ""],
];
function Plot({
  points,
  index,
  pick,
  metric,
}: {
  points: Point[];
  index: number;
  pick: (i: number) => void;
  metric: Metric;
}) {
  const [key, title, unit, scale = 1] = metric;
  const values = points.map((p) => p.values?.[key]);
  const max = Math.max(1, ...values.map((v) => v ?? 0));
  const x = (i: number) => 5 + (390 * i) / (values.length - 1);
  const y = (v: number) => 95 - (86 * v) / max;
  const v = values[index];
  return (
    <figure className="block">
      <figcaption>
        {title}{" "}
        <strong>
          {v == null
            ? "Нет замера"
            : (unit === "USD"
                ? v.toLocaleString("ru-RU", { maximumSignificantDigits: 5 })
                : num(v / scale)) +
              " " +
              unit}
        </strong>
      </figcaption>
      <svg
        aria-hidden="true"
        className="chart"
        viewBox="0 0 400 105"
        onClick={(e) => {
          const rect = e.currentTarget.getBoundingClientRect();
          pick(
            Math.max(
              0,
              Math.min(
                points.length - 1,
                Math.round(
                  ((((e.clientX - rect.left) * 400) / rect.width - 5) / 390) *
                    (points.length - 1),
                ),
              ),
            ),
          );
        }}
      >
        <path
          d="M5 95H395M5 52H395M5 9H395"
          stroke="#c8cec5"
          strokeDasharray="3 4"
        />
        <path d={"M" + x(index) + " 0V102"} stroke="#9c381b" />
        {values.map((v, i) =>
          v == null ? null : (
            <g key={i}>
              {values[i - 1] != null && (
                <line
                  x1={x(i - 1)}
                  x2={x(i)}
                  y1={y(values[i - 1]!)}
                  y2={y(v)}
                  stroke="#006352"
                  strokeWidth={2}
                />
              )}
              <circle
                cx={x(i)}
                cy={y(v)}
                r={index === i ? 4 : 2}
                fill="#006352"
              />
            </g>
          ),
        )}
      </svg>
      <small className="axis">
        <span>{date(points[0].at)}</span>
        <span>{date(points[points.length - 1].at)}</span>
      </small>
    </figure>
  );
}
export function Telemetry() {
  const [model, chooseModel] = useState("");
  const [stage, filter] = useState("");
  const [tab, switchTo] = useState(0);
  const ranges = [
    [0, metrics.findIndex((m) => m[0] === "calls")],
    [
      metrics.findIndex((m) => m[0] === "calls"),
      metrics.findIndex((m) => m[0] === "used"),
    ],
    [
      metrics.findIndex((m) => m[0] === "used"),
      metrics.findIndex((m) => m[0] === "queries"),
    ],
    [metrics.findIndex((m) => m[0] === "queries"), metrics.length],
  ];
  const [hours, period] = useState(1),
    [index, pick] = useState(-1),
    [tick, refresh] = useState(0),
    [paused, pause] = useState(false);
  useEffect(() => {
    if (paused) return;
    const timer = setInterval(() => refresh((t) => t + 1), 60000);
    return () => clearInterval(timer);
  }, [paused]);
  const { data, error } = useGet<Point[]>(
    "telemetry/series?hours=" +
      hours +
      (stage ? "&stage=" + stage : "") +
      (model ? "&model=" + encodeURIComponent(model) : ""),
    tick,
  );
  const { data: health, error: issue } = useGet<{
    measured: string | null;
    fresh: boolean;
    backup: string | null;
    critical_space: boolean;
    models: string[];
    budget: { daily: number; spent: number };
    alerts: {
      message: string;
      code: string;
      started: string;
      resolved?: string;
      seconds: number;
    }[];
    sources: {
      id: number;
      paused: boolean;
      checked?: string;
      waiting: number;
      errors: number;
      age?: number;
    }[];
  }>("telemetry/health", tick);
  const i = index === -1 ? (data?.length || 1) - 1 : index;
  return (
    <div className="stack">
      <div className="between">
        <h1>Телеметрия</h1>
        <select
          hidden={tab !== 1}
          aria-label="Этап модели"
          value={stage}
          onChange={(e) => filter(e.target.value)}
        >
          <option value="">Все этапы</option>
          <option value="text">Текст</option>
          <option value="photo">Фото</option>
          <option value="video">Видео</option>
          <option value="audio">Речь</option>
          <option value="embedding">Векторы</option>
        </select>
        {tab === 1 && (
          <select
            aria-label="Модель"
            value={model}
            onChange={(e) => chooseModel(e.target.value)}
          >
            <option value="">Все модели</option>
            {health?.models.map((name) => (
              <option key={name}>{name}</option>
            ))}
          </select>
        )}
        <a href="#queue">К очереди</a>
        <div className="row">
          <select
            aria-label="Период"
            value={hours}
            onChange={(e) => {
              period(+e.target.value);
              pick(-1);
            }}
          >
            <option value="1">Час</option>
            <option value="24">Сутки</option>
            <option value="168">7 дней</option>
            <option value="720">30 дней</option>
          </select>
          <button onClick={() => pause(!paused)}>
            {paused ? "Продолжить" : "Пауза"}
          </button>
        </div>
      </div>
      {(error || issue) && <p role="alert">{error || issue}</p>}
      <div className={"note" + (health?.fresh ? "" : " warnbox")}>
        {health?.fresh ? "Данные актуальны" : "Нет свежего замера"} ·{" "}
        {health?.measured ? date(health.measured) : "ожидаем сборщик"}
      </div>
      {health?.critical_space && (
        <p role="alert" className="note warnbox">
          Критически мало места. Новые замеры приостановлены.{" "}
          <a href="#storage">Проверить хранилище</a>
        </p>
      )}
      {health && tab === 1 && (
        <div>
          Сегодня по Москве · все модели с резервами ·{" "}
          {health.budget.spent.toFixed(6)} из {health.budget.daily.toFixed(2)}{" "}
          USD <a href="#models">Настроить бюджет</a>
        </div>
      )}
      {health && (
        <details>
          <summary>
            Предупреждения · {health.alerts.filter((x) => !x.resolved).length}{" "}
            открыто · Источники · {health.sources.length}
          </summary>
          <p>
            Последняя копия · {health.backup ? date(health.backup) : "пока нет"}
          </p>
          {health.alerts.map((x) => (
            <p
              className={x.resolved ? "note" : "note warnbox"}
              key={x.code + x.started}
            >
              {x.resolved ? "Восстановлено " + date(x.resolved) : x.message}
              <small>
                {x.resolved ? x.message + " " : ""}С {date(x.started)} ·{" "}
                {num(x.seconds / 60)} мин
              </small>
            </p>
          ))}
          {health.sources.map((s) => (
            <div key={s.id} className="item">
              <a href={"#queue/" + s.id}>Канал № {s.id} · задания</a>
              <div>
                {s.paused
                  ? "Пауза"
                  : s.checked
                    ? date(s.checked)
                    : "Не проверен"}
                <small>
                  Ожидает {s.waiting} · ошибок {s.errors}{" "}
                  {s.age != null ? " · до " + num(s.age) + " с" : ""}
                </small>
              </div>
            </div>
          ))}
          <a href="#storage">К прогнозу места</a>
        </details>
      )}
      {data && (
        <>
          <label>
            Начало интервала · {date(data[i].at)} · Замеров {data[i].samples} из{" "}
            {data[i].expected}{" "}
            {data[i].samples < data[i].expected ? " · Есть пропуски" : ""}
            <input
              type="range"
              min={0}
              max={data.length - 1}
              value={i}
              onChange={(e) => pick(+e.target.value)}
            />
          </label>
          <div className="row">
            {[
              "Публикации",
              "Модели и расходы",
              "Ресурсы и очередь",
              "Поиск и Заря",
            ].map((label, n) => (
              <button
                key={label}
                aria-pressed={tab === n}
                className={tab === n ? "primary" : ""}
                onClick={() => switchTo(n)}
              >
                {label}
              </button>
            ))}
          </div>
          <div className="plots">
            {metrics.slice(...ranges[tab]).map((m) => (
              <Plot key={m[0]} metric={m} points={data} pick={pick} index={i} />
            ))}
          </div>
        </>
      )}
    </div>
  );
}
