import { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import Chat from "./Chat.jsx";
import Staff from "./Staff.jsx";
import { api, Header } from "./shared.jsx";
import "./styles.css";

function QR() {
  const [url, setUrl] = useState("");
  const [feedback, setFeedback] = useState("");
  const input = useRef(null);
  useEffect(() => {
    let active = true;
    api("/api/share").then((settings) => {
      if (!active) return;
      setUrl(settings.url);
      if (!settings.public_configured) {
        setFeedback("Для доступа с телефона через мобильную сеть задайте публичный HTTPS-адрес сервера.");
      }
    }).catch((error) => {
      if (active) setFeedback(error.message);
    });
    return () => { active = false; };
  }, []);

  async function copy() {
    try {
      await navigator.clipboard.writeText(url);
      setFeedback("Ссылка скопирована.");
    } catch {
      input.current.select();
      setFeedback("Ссылка выделена. Скопируйте её вручную.");
    }
  }

  return (
    <>
      <Header />
      <main className="qr-layout">
        <section className="qr-card">
          <h1>Открыть чат на телефоне</h1>
          <p>Наведите камеру на QR-код или перешлите ссылку.</p>
          <img className="qr-image" src="/qr.png" width="256" height="256" alt="QR-код для входа в чат COMPASS" />
          <label className="sr-only" htmlFor="share-url">Ссылка на чат</label>
          <input id="share-url" ref={input} readOnly value={url} aria-describedby="share-feedback" />
          <div className="qr-actions">
            <button className="button primary" type="button" disabled={!url} onClick={copy}>Копировать ссылку</button>
            <a href="/qr.png" className="button subtle" download="COMPASS-QR.png">Скачать QR</a>
          </div>
          <p className="form-feedback" id="share-feedback" role="status">{feedback}</p>
        </section>
      </main>
    </>
  );
}

const views = {
  "/": ["Чат поддержки", <Chat />],
  "/volunteer": ["Кабинет волонтёра", <Staff inbox={false} />],
  "/coordinator": ["Кабинет координатора", <Staff inbox />],
  "/qr": ["QR для чата", <QR />],
};

const [title, page] = views[location.pathname] ?? views["/"];
document.title = `${title} · COMPASS`;
createRoot(document.getElementById("root")).render(page);
