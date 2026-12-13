import { useGet } from "./api";

type Settings = {
  key: boolean;
  models: { stage: string; provider: string; model: string }[];
  daily_usd: number;
  spent: number;
};

export function TextAnalysis({
  enabled,
  change,
  compact = false,
}: {
  enabled: boolean;
  change: (enabled: boolean) => void;
  compact?: boolean;
}) {
  const { data, error } = useGet<Settings>("models");
  const model = data?.models.find((m) => m.stage === "text");
  const id = compact ? "picker-text-info" : "source-text-info";
  let hint = "Проверяем настройки модели…";
  if (!enabled) hint = "Только локальная разметка.";
  else if (error) hint = "Проверьте модель и бюджет в разделе «Модели».";
  else if (data && model) {
    hint =
      model.provider !== "openai"
        ? "Сейчас работает локальная разметка. Выберите OpenAI в разделе «Модели»."
        : !data.key
          ? "Нужен ключ OpenAI. Локальная разметка работает."
          : +data.spent >= +data.daily_usd
            ? "Бюджет исчерпан. Доступна локальная разметка."
            : "OpenAI · " + model.model + " · в пределах дневного бюджета.";
  }
  return (
    <div>
      <label className="check">
        <input
          type="checkbox"
          checked={enabled}
          onChange={(e) => change(e.target.checked)}
          aria-describedby={id}
        />
        Анализировать текст и подписи
      </label>
      <small id={id} role="status">
        {!compact &&
          enabled &&
          "Модель выделяет рубрики, имена, даты, события и ключевые слова. "}
        {hint}
      </small>
    </div>
  );
}
