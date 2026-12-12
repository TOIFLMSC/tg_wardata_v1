import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { api } from "./api";
import { Archive } from "./Archive";
import { Telemetry } from "./Telemetry";
import "../../docs/ui/style.css";
import "./style.css";

type Role = "reader" | "admin";
type Session = { role: Role };
function Login({ enter }: { enter: (s: Session) => void }) {
  const [error, setError] = useState("");
  return (
    <main className="login">
      <h1>Вход в архив</h1>
      <form
        onSubmit={async (e) => {
          e.preventDefault();
          try {
            enter(
              await api<Session>(
                "login",
                Object.fromEntries(new FormData(e.currentTarget)),
              ),
            );
          } catch (err) {
            setError((err as Error).message);
          }
        }}
      >
        <label>
          Роль
          <select name="role">
            <option value="admin">Администратор</option>
            <option value="reader">Читатель</option>
          </select>
        </label>
        <label>
          Локальный ключ
          <input
            name="password"
            autoComplete="current-password"
            type="password"
            required
          />
        </label>
        {error && <p role="alert">{error}</p>}
        <button className="primary">Войти</button>
      </form>
    </main>
  );
}

import { Sources, ImportPage } from "./Sources";
import { Models } from "./Models";
import { Storage } from "./Storage";
import { Queue } from "./Queue";
function App() {
  const [session, set] = useState<Session | null>();
  const [page, go] = useState(location.hash.slice(1) || "archive");
  useEffect(() => {
    const leave = () => set(null),
      sync = () => go(location.hash.slice(1) || "archive");
    api<Session>("me").then(set, leave);
    window.addEventListener("signedout", leave);
    window.addEventListener("hashchange", sync);
    return () => {
      window.removeEventListener("signedout", leave);
      window.removeEventListener("hashchange", sync);
    };
  }, []);
  const admin = session?.role === "admin";
  const pages: Record<string, string> = { archive: "Поиск" };
  if (admin)
    Object.assign(pages, {
      sources: "Источники",
      import: "Импорт",
      queue: "Очередь",
      storage: "Хранилище",
      models: "Модели",
      telemetry: "Телеметрия",
    });
  const [section, source] = page.split("/");
  const current = Object.hasOwn(pages, section) ? section : "archive";
  return (
    <>
      <header>
        <div className="wrap bar">
          <a className="brand" href="#archive">
            <svg width="26" height="27" viewBox="0 0 26 27" aria-hidden="true">
              <path
                stroke="#f6ac6c"
                strokeWidth="4"
                d="M2 4H24M2 13H18M2 22H24"
              />
            </svg>
            WarData
          </a>
          {session && (
            <>
              <nav>
                {Object.entries(pages).map(([id, title]) => (
                  <a
                    key={id}
                    href={"#" + id}
                    aria-current={current === id ? "page" : undefined}
                  >
                    {title}
                  </a>
                ))}
              </nav>
              <button
                className="logout"
                onClick={() => api("logout", {}).then(() => set(null))}
              >
                Выйти
              </button>
            </>
          )}
        </div>
      </header>
      {session === undefined ? null : !session ? (
        <Login enter={set} />
      ) : (
        <main className="wrap">
          {current === "archive" && <Archive admin={admin} />}
          {current === "sources" && <Sources />}
          {current === "import" && <ImportPage />}
          {current === "queue" && (
            <Queue source={Number(source) || undefined} />
          )}
          {current === "storage" && <Storage />}
          {current === "models" && <Models />}
          {current === "telemetry" && <Telemetry />}
        </main>
      )}
    </>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
