import { useEffect, useState } from "react";

export async function api<T>(
  url: string,
  body?: unknown,
  options: RequestInit = {},
): Promise<T> {
  const response = await fetch("/v1/" + url, {
    method: body === undefined ? "GET" : "POST",
    body:
      body instanceof FormData
        ? body
        : body === undefined
          ? undefined
          : JSON.stringify(body),
    ...options,
    headers: {
      "X-WarData": "1",
      ...(body instanceof FormData
        ? {}
        : { "Content-Type": "application/json" }),
      ...options.headers,
    },
  });
  if (!response.ok) {
    if (response.status === 401) window.dispatchEvent(new Event("signedout"));
    throw new Error(
      (await response.json().catch(() => ({}))).detail || "Сервис недоступен",
    );
  }
  return response.json();
}
export function useGet<T>(url: string, version = 0) {
  const [result, set] = useState<{ url: string; data?: T; error?: string }>({
    url: "",
  });
  useEffect(() => {
    let stale = false;
    if (url)
      api<T>(url).then(
        (data) => {
          if (!stale) set({ url, data });
        },
        (err) => {
          if (!stale) set({ url, error: err.message });
        },
      );
    return () => {
      stale = true;
    };
  }, [url, version]);
  return result.url === url ? result : { data: undefined, error: undefined };
}
export const date = (iso: string) =>
  new Date(iso).toLocaleString("ru-RU", {
    timeZone: "Europe/Moscow",
    dateStyle: "medium",
    timeStyle: "short",
  }) + " МСК";
export const num = (n: number) =>
  n.toLocaleString("ru-RU", { maximumFractionDigits: 2 });
