import { useState } from "react";
import { api, num, date, useGet } from "./api";

type Forecast = {
  projected: number;
  deficit: number;
  recommended: number;
  cleanup_days: number | null;
  full_days: number | null;
  daily: number;
  days: number;
};
type Info = {
  quota: number;
  used: number;
  reserved: number;
  disk_free: number;
  free: number;
  warning: boolean;
  files: number;
  database: number;
  thumbs: number;
  pinned: number;
  logical: number;
  dedup: number;
  forecast: Forecast | null;
  rates: { days: number; trend: number | null; "7": number; "30": number };
  backlog: number;
  cleanup: boolean;
  as_of: string;
  pace: number;
};
type Preview = {
  id: string;
  eligible: number;
  bytes: number;
  oldest?: string;
  latest?: string;
  protected: number;
  examples: { example: number; size: number }[];
};
export const size = (n: number) =>
  n >= 1e9
    ? num(n / 1e9) + " ГБ"
    : n >= 1e6
      ? num(n / 1e6) + " МБ"
      : n >= 1e3
        ? num(n / 1e3) + " КБ"
        : num(n) + " Б";
const daysLabel = (n: number | null) =>
  n === null ? "Нет роста" : n === 0 ? "Порог достигнут" : num(n) + " дн.";

function Policy({ info, update }: { info: Info; update: () => void }) {
  const [busy, wait] = useState(false);
  const [preview, set] = useState<Preview>(),
    [issue, fail] = useState("");
  const [quota, limit] = useState(info.quota / 1e9),
    [cleanup, enable] = useState(info.cleanup);
  async function run() {
    if (busy) return;
    wait(true);
    fail("");
    try {
      if (!preview)
        set(
          await api<Preview>("maintenance/preview", {
            quota: Math.round(quota * 1e9),
            cleanup,
          }),
        );
      else {
        await api("maintenance/confirm", { id: preview.id });
        set(undefined);
        update();
      }
    } catch (e) {
      set(undefined);
      fail((e as Error).message);
    } finally {
      wait(false);
    }
  }
  return (
    <aside className="block">
      <h2>Правила хранения</h2>
      <p>
        Автоочистка {info.cleanup ? "включена" : "выключена"}. Закреплено
        оригиналов · {info.pinned}
      </p>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          run();
        }}
      >
        <label>
          Общий лимит, ГБ
          <input
            type="number"
            step=".1"
            required
            min={1}
            max={20}
            disabled={busy}
            value={quota}
            onChange={(e) => {
              limit(+e.target.value);
              set(undefined);
            }}
          />
        </label>
        <label className="check">
          <input
            type="checkbox"
            disabled={busy}
            checked={cleanup}
            onChange={(e) => {
              enable(e.target.checked);
              set(undefined);
            }}
          />
          Автоматически удалять старые полные файлы
        </label>
        <p>
          Предупреждение при 80%. Если автоочистка включена, при заполнении на
          90% она освобождает место до 80%, пока есть подходящие файлы. Защищены
          тексты, поисковые признаки, превью, закреплённые файлы и вложения
          первых семи дней.
        </p>
        {preview && (
          <div className="note">
            <b>Можно освободить {size(preview.bytes)}</b>
            <p>
              Подходят {preview.eligible} · защищены {preview.protected}
            </p>
            {preview.oldest && preview.latest && (
              <small>
                Публикации от {date(preview.oldest)} до {date(preview.latest)}
              </small>
            )}
            {preview.examples.map((x) => (
              <small key={x.example}>
                Вложение № {x.example} · {size(x.size)}
              </small>
            ))}
            <p>
              {cleanup
                ? "Подтверждение разрешит последующую автоматическую очистку."
                : "После подтверждения автоочистка останется выключенной."}
            </p>
          </div>
        )}
        {issue && <p role="alert">{issue}</p>}
        <button disabled={busy} className="primary">
          {preview ? "Подтвердить правила" : "Рассчитать без удаления"}
        </button>
      </form>
    </aside>
  );
}

export function Storage() {
  const today = new Date().toLocaleDateString("sv-SE", {
    timeZone: "Europe/Moscow",
  });
  const [period, choose] = useState("year"),
    [target, pick] = useState(today);
  const [daily, manual] = useState(""),
    [tick, refresh] = useState(0);
  const horizon = period === "year" ? today.slice(0, 4) + "-12-31" : target;
  const days = ["year", "date"].includes(period)
    ? Math.max(
        0,
        Math.round((Date.parse(horizon) - Date.parse(today)) / 86400000),
      )
    : +period;
  const { data: info, error } = useGet<Info>(
    "storage?days=" +
      (days || 0) +
      (daily ? "&daily=" + Math.round(+daily * 1e9) : ""),
    tick,
  );
  const f = info?.forecast;
  return (
    <>
      <div className="between">
        <h1>Хранилище</h1>
        <button onClick={() => refresh((t) => t + 1)}>Обновить</button>
      </div>
      {error && <p role="alert">{error}</p>}
      {info && (
        <div className="grid">
          <section className="block">
            <div className="between">
              <h2>
                {size(info.used)} из {size(info.quota)}
              </h2>
              <strong>{num((100 * info.used) / info.quota)}%</strong>
            </div>
            <svg
              className="chart"
              viewBox="0 0 600 38"
              aria-label="Заполнение квоты"
            >
              <rect width="600" height="22" fill="#dbe5db" />
              <rect
                width={Math.min(600, (600 * info.used) / info.quota)}
                height="22"
                fill={info.warning ? "#9c381b" : "#006352"}
              />
              <path d="M480 0V28M540 0V28" stroke="#142d2d" strokeWidth="2" />
            </svg>
            <div className="pair">
              <div>
                <small>Доступно по квоте и диску</small>
                <span className="big">{size(info.free)}</span>
              </div>
              <div>
                <small>Свободно на диске</small>
                <span className="big">{size(info.disk_free)}</span>
              </div>
            </div>
            <dl>
              <dt>Файлы</dt>
              <dd>{size(info.files)}</dd>
              <dt>База с превью</dt>
              <dd>
                {size(info.database)} · превью {size(info.thumbs)}
              </dd>
              <dt>Прочее и WAL</dt>
              <dd>
                {size(Math.max(0, info.used - info.files - info.database))}
              </dd>
              <dt>Резервы</dt>
              <dd>{size(info.reserved)}</dd>
              <dt>Экономия на повторах</dt>
              <dd>{size(info.dedup)}</dd>
            </dl>
            {info.warning && (
              <p className="note warnbox">
                Занято более 80% с учётом резервов.
              </p>
            )}
            <h2>Прогноз без очистки</h2>
            <div className="formgrid">
              <label>
                Горизонт
                <select value={period} onChange={(e) => choose(e.target.value)}>
                  <option value="year">До конца года</option>
                  {[30, 90, 365].map((n) => (
                    <option key={n} value={n}>
                      {n} дней
                    </option>
                  ))}
                  <option value="date">Своя дата</option>
                </select>
              </label>
              {period === "date" && (
                <label>
                  До даты
                  <input
                    type="date"
                    min={today}
                    value={target}
                    onChange={(e) => pick(e.target.value)}
                  />
                </label>
              )}
              <label>
                Свой темп, ГБ/сутки
                <input
                  type="number"
                  min="0"
                  step=".01"
                  placeholder="По замерам"
                  value={daily}
                  onChange={(e) => manual(e.target.value)}
                />
              </label>
            </div>
            {f ? (
              <>
                <p className="note">
                  Через {f.days} дн. потребуется <b>{size(f.projected)}</b>.
                  Сверх лимита · {size(f.deficit)}. Для 20% свободного места ·{" "}
                  {size(f.recommended)}.
                </p>
                <dl>
                  <dt>До 90%</dt>
                  <dd>{daysLabel(f.cleanup_days)}</dd>
                  <dt>До заполнения</dt>
                  <dd>{daysLabel(f.full_days)}</dd>
                  <dt>Прирост в день</dt>
                  <dd>{size(f.daily)}</dd>
                </dl>
              </>
            ) : (
              <p className="note">
                Мало данных. Введите свой темп или дождитесь трёх дней
                наблюдений.
              </p>
            )}
            <small>
              Средний прирост файлов за 7 и 30 дней · {size(info.rates["7"])} и{" "}
              {size(info.rates["30"])} в сутки. Ожидают загрузки ·{" "}
              {size(info.backlog)}. Темп истории · {size(info.pace)} в сутки.
              Измерено {date(info.as_of)}.
            </small>
          </section>
          <Policy info={info} update={() => refresh((t) => t + 1)} key={tick} />
        </div>
      )}
    </>
  );
}
