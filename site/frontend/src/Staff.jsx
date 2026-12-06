import { useCallback, useEffect, useState } from "react";
import Queue from "./Queue.jsx";
import { Icon, Layout } from "./Chrome.jsx";
import { api, timeLabel, useAction, usePolling } from "./shared.jsx";
import "./staff.css";

function Login({ inbox, busy, onLogin, feedback }) {
  return (
    <main className="staff-login">
      <section className="staff-login-card">
        <span className="staff-login-icon"><Icon name="lock" size={25} /></span>
        <h1>{inbox ? "Вход для координатора" : "Вход для сотрудников"}</h1>
        <form onSubmit={(event) => {
          event.preventDefault();
          const data = new FormData(event.currentTarget);
          onLogin({ username: data.get("username"), password: data.get("password") });
        }}>
          <label htmlFor="username">Логин</label>
          <input id="username" name="username" autoComplete="username" autoCapitalize="none" required maxLength={32} />
          <label htmlFor="password">Пароль</label>
          <input id="password" name="password" type="password" autoComplete="current-password" required maxLength={128} />
          {feedback && <p className="staff-notice" role="alert">{feedback}</p>}
          <button className="staff-button staff-primary" type="submit" disabled={busy}>
            {busy ? "Входим…" : "Войти"}
          </button>
        </form>
      </section>
    </main>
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
    <main className="staff-main">
      <header className="staff-page-head">
        <h1>Уведомления координатора</h1>
        {snapshot && <p>{snapshot.channel === "demo" ? "Тестовый почтовый ящик" : "Доставка на почту координатора"}</p>}
      </header>
      {feedback && <p className="staff-notice" role="status">{feedback}</p>}
      {!snapshot && !feedback && <p className="staff-empty" role="status">Загружаем уведомления…</p>}
      {snapshot && <div className="staff-alerts">
        {!snapshot.events.length && <p className="staff-empty">Уведомлений пока нет</p>}
        {snapshot.events.map((event) => (
          <a className="staff-alert-row" key={event.id} href={`/volunteer?ticket=${event.ticket_id}`}>
            <span><strong>{event.title}</strong><small>Обращение № {event.ticket_id}, {new Date(event.created_at * 1000).toLocaleDateString("ru-RU")}, {timeLabel(event.created_at)}</small></span>
            <span className="staff-row-status">{deliveryStatus(event)}</span><Icon name="right" size={16} />
          </a>
        ))}
      </div>}
    </main>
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

  if (!user) {
    const back = <a className="staff-back" href="/"><Icon name="left" size={16} />К чату</a>;
    return <Layout variant="utility" rail={back} mobileBack={{ href: "/", label: "К чату" }}>
      {user === undefined ? <main className="staff-main"><p className="staff-empty" role="status">Проверяем вход…</p></main> :
        <Login inbox={inbox} busy={busy} onLogin={login} feedback={feedback} />}
    </Layout>;
  }
  const role = user.role === "coordinator" ? "Координатор" : "Волонтёр";
  const profile = <div className="staff-profile">
    <span className="staff-profile-icon"><Icon name="person" size={20} /></span>
    <span><strong>{role}</strong><small>На смене</small></span>
  </div>;
  const layoutProps = { user, onLogout: logout, railFooter: profile, mobileLabel: "На смене" };
  if (!inbox) return <Queue user={user} onExpired={onExpired} layoutProps={layoutProps} sessionFeedback={feedback} />;
  return <Layout {...layoutProps} variant="staff" rail={<a className="staff-back" href="/volunteer"><Icon name="left" size={17} />К очереди</a>}>
    {feedback && <p className="staff-notice" role="status">{feedback}</p>}
    {user.role === "coordinator" ? <Inbox onExpired={onExpired} /> :
      <main className="staff-main"><header className="staff-page-head"><h1>Уведомления координатора</h1></header>
        <p className="staff-empty">Для входа в этот раздел нужна учётная запись координатора.</p>
        <a className="staff-button" href="/volunteer">К очереди обращений</a>
      </main>}
  </Layout>;
}
