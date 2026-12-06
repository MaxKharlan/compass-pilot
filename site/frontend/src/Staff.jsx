import { useCallback, useEffect, useState } from "react";
import Queue from "./Queue.jsx";
import { api, Header, timeLabel, useAction, usePolling } from "./shared.jsx";

function Login({ inbox, busy, onLogin }) {
  return (
    <section className="login-card">
      <h1>{inbox ? "Кабинет координатора" : "Вход для сотрудников"}</h1>
      <form className="login-form" onSubmit={(event) => {
        event.preventDefault();
        const data = new FormData(event.currentTarget);
        onLogin({ username: data.get("username"), password: data.get("password") });
      }}>
        <label htmlFor="username">Логин</label>
        <input id="username" name="username" autoComplete="username" required maxLength={32} />
        <label htmlFor="password">Пароль</label>
        <input id="password" name="password" type="password" autoComplete="current-password" required maxLength={128} />
        <button className="button primary" type="submit" disabled={busy}>Войти</button>
      </form>
    </section>
  );
}

function deliveryStatus(event) {
  if (event.delivered_at) {
    return event.delivery_channel === "email" ? "Отправлено на почту" : "Доставлено в тестовый ящик";
  }
  return event.attempts ? "Ожидает повторной отправки" : "В очереди отправки";
}

function Inbox({ onExpired }) {
  const [snapshot, setSnapshot] = useState(null);
  const [feedback, setFeedback] = useState("");
  const refresh = useCallback(async (active) => {
    try {
      const latest = await api("/api/coordinator/inbox");
      if (active()) {
        setSnapshot(latest);
        setFeedback("");
      }
    } catch (error) {
      if (!active()) return;
      if (error.status === 401) onExpired();
      else setFeedback(error.message);
    }
  }, [onExpired]);
  usePolling(refresh, 2200);

  return (
    <>
      <div className="staff-intro"><div>
        <h1>Уведомления координатора</h1>
        {snapshot && <p>{snapshot.channel === "demo" ? "Тестовый почтовый ящик" : "Доставка на почту координатора"}</p>}
      </div></div>
      {feedback && <p className="staff-feedback" role="status">{feedback}</p>}
      {snapshot && <div className="inbox-list">
        {!snapshot.events.length && <p className="empty-state">Уведомлений пока нет.</p>}
        {snapshot.events.map((event) => (
          <article className="inbox-row" key={event.id}>
            <div>
              <a href={`/volunteer?ticket=${event.ticket_id}`}>{event.title} #{event.ticket_id}</a>
              <p>Создано в {timeLabel(event.created_at)}</p>
            </div>
            <span className="badge">{deliveryStatus(event)}</span>
          </article>
        ))}
      </div>}
    </>
  );
}

export default function Staff({ inbox }) {
  const [user, setUser] = useState(undefined);
  const [feedback, setFeedback] = useState("");
  const { busy, run } = useAction();

  useEffect(() => {
    let active = true;
    api("/api/staff/session").then((session) => {
      if (active) setUser(session);
    }).catch((error) => {
      if (!active) return;
      setUser(null);
      if (error.status !== 401) setFeedback(error.message);
    });
    return () => { active = false; };
  }, []);

  const onExpired = useCallback(() => {
    setUser(null);
    setFeedback("Сессия закончилась. Войдите снова.");
  }, []);

  function login(credentials) {
    run(async () => {
      setFeedback("");
      try {
        setUser(await api("/api/staff/login", credentials));
      } catch (error) {
        setFeedback(error.message);
      }
    });
  }

  function logout() {
    run(async () => {
      setFeedback("");
      try {
        await api("/api/staff/logout", {});
        setUser(null);
      } catch (error) {
        setFeedback(error.message);
      }
    });
  }

  return (
    <>
      <Header staff user={user} onLogout={logout} />
      <main className="staff-layout">
        {user === null && <Login inbox={inbox} busy={busy} onLogin={login} />}
        {feedback && <p className="staff-feedback" role="status">{feedback}</p>}
        {user && !inbox && <Queue user={user} onExpired={onExpired} />}
        {user && inbox && (user.role === "coordinator" ? <Inbox onExpired={onExpired} /> :
          <p className="staff-feedback" role="status">Для входа в этот раздел нужна учётная запись координатора.</p>)}
      </main>
    </>
  );
}
