import { useState } from "react";
import { api } from "./api";
import { size } from "./Storage";
export type Asset = {
  id: number;
  kind: string;
  state: string;
  has_thumb: boolean;
  reason?: string;
  pinned: boolean;
  original_state: string;
  original_sha: string;
  size: number;
  mime: string;
  compression: string;
};
export function Attachment({ item, admin }: { item: Asset; admin: boolean }) {
  const url = "/v1/assets/" + item.id;
  const [pinned, pin] = useState(item.pinned),
    [error, fail] = useState("");
  const available = ["original", "compressed"].includes(item.state);
  return (
    <figure>
      <figcaption>
        Вложение № {item.id} ·{" "}
        {(
          {
            original: "Оригинал",
            compressed: "Сжатая копия",
            preview: "Только превью",
            pending: "Ожидает загрузки",
            blocked_by_grant: "Нет допуска",
          } as Record<string, string>
        )[item.state] || "Не загружено"}{" "}
        {item.reason}
      </figcaption>
      {item.has_thumb && (
        <img src={url + "?thumbnail=true"} alt={"Превью вложения " + item.id} />
      )}
      {available && (
        <>
          {item.kind === "video" && (
            <video controls preload="metadata" src={url} />
          )}
          {item.kind === "audio" && (
            <audio controls preload="metadata" src={url} />
          )}
          <p>
            <a href={url} target="_blank" rel="noreferrer">
              Открыть файл · {size(item.size)}
            </a>
          </p>
        </>
      )}
      {item.original_state === "present" && admin && (
        <button
          onClick={() =>
            api(
              "assets/" + item.id + "/pin",
              { pinned: !pinned },
              { method: "PUT" },
            ).then(
              () => pin(!pinned),
              (e) => fail(e.message),
            )
          }
        >
          {pinned ? "Открепить оригинал" : "Закрепить оригинал"}
        </button>
      )}
      {error && <p role="alert">{error}</p>}
      {item.original_sha && <small>SHA-256 · {item.original_sha}</small>}
    </figure>
  );
}
