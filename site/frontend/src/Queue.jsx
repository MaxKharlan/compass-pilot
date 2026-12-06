import { useCallback, useEffect, useRef, useState } from "react";
import { Icon, Layout } from "./Chrome.jsx";
import TicketDetail from "./TicketDetail.jsx";
import { api, duration, timeLabel, useAction, usePolling } from "./shared.jsx";

const ticketPath = (id) => `/api/staff/tickets/${id}`;
const ticketPreview = (ticket) => ticket.preview || ticket.topic || (ticket.urgent ? "Запрошена срочная помощь" : "Обращение без сообщения");

function triageLabel(ticket) {
  if (!ticket?.rag_state) return "";
  if (ticket.rag_state === "pending") return "Можно оценить вручную · ожидается подсказка RAG";
  if (ticket.rag_level) return `Подсказка RAG по срочности · ${ticket.rag_level}/4`;
  return "Нужна оценка волонтёра";
}

function waitNotice(ticket, queue) {
  if (!ticket || ticket.closed_at || ticket.first_reply_at) return "";
  const age = Math.max(0, queue.now - ticket.created_at);
  if (age >= queue.target_seconds) return `Нет первого ответа · ${duration(age)}`;
  if (ticket.first_read_at || age < queue.screen_seconds) return "";
  return age >= queue.alert_seconds
    ? `Ожидает прочтения · ${duration(age)}`
    : `Пора прочитать · ${duration(age)}`;
}

function linkedTicket() {
  const id = Number(new URLSearchParams(location.search).get("ticket"));
  return Number.isSafeInteger(id) && id > 0 ? id : null;
}

function QueueFilters({ filter, count, onFilter }) {
  return <nav className="staff-filters" aria-label="Состояние обращений">
    {[["open", "Активные", "inbox"], ["closed", "Закрытые", "archive"]].map(([value, label, icon]) => (
      <button key={value} type="button" aria-pressed={filter === value} onClick={() => onFilter(value)}>
        <Icon name={icon} size={19} />{label}{value === "open" && count !== undefined && <b>{count}</b>}
      </button>
    ))}
  </nav>;
}

function QueueSection({ title, urgent, tickets, queue, onSelect, recent }) {
  if (!tickets.length) return null;
  return <section className={`staff-queue-section${urgent ? " staff-urgent-section" : ""}`}>
    <h2>{urgent && <Icon name="flag" size={17} />}{title}</h2>
    {tickets.map((ticket) => {
      const age = Math.max(0, queue.now - ticket.created_at);
      const notice = waitNotice(ticket, queue);
      const timing = ticket.closed_at ? `Закрыто в ${timeLabel(ticket.closed_at)}` :
        ticket.first_read_at ? `Прочитано в ${timeLabel(ticket.first_read_at)}` : `Ожидает прочтения ${duration(age)}`;
      const status = ticket.closed_at ? "Закрыто" : ticket.assigned_to ? "В работе" : "Ожидает";
      return <button className={`staff-ticket${urgent ? " urgent" : ""}${recent === ticket.id ? " recent" : ""}`}
        type="button" key={ticket.id} onClick={() => onSelect(ticket.id)}>
        <span className="staff-ticket-id"><strong>№ {ticket.id}</strong>
          <time dateTime={new Date(ticket.created_at * 1000).toISOString()} title={timing}>{timeLabel(ticket.created_at)}</time></span>
        <span className="staff-ticket-content"><span className="staff-ticket-preview">{ticketPreview(ticket)}</span>
          {ticket.rag_state && <span className="staff-triage">{triageLabel(ticket)}</span>}
          {notice && <small>{notice}</small>}
        </span>
        <span className={`staff-row-status${ticket.assigned_to && !ticket.closed_at ? " assigned" : ""}`}>{status}</span>
        <Icon name="right" size={15} />
      </button>;
    })}
  </section>;
}

function DetailRail({ visible, selected, onSelect, onBack, filter, busy }) {
  return <div className="staff-detail-nav">
    <button type="button" className="staff-back" onClick={onBack}><Icon name="left" size={16} />К очереди</button>
    <h2>{filter === "closed" ? "Закрытые обращения" : "Активные обращения"}</h2>
    <nav className="staff-mini-list" aria-label="Открыть другое обращение">
      {visible.map((ticket) => <button type="button" key={ticket.id} disabled={busy} aria-current={ticket.id === selected ? "page" : undefined} onClick={() => onSelect(ticket.id)}>
        <span className="staff-mini-top"><b>№ {ticket.id}{Boolean(ticket.urgent) && <em>Срочно</em>}</b><time>{timeLabel(ticket.created_at)}</time></span>
        <span className="staff-mini-preview">{ticketPreview(ticket)}</span>
      </button>)}
    </nav>
  </div>;
}

function QueueHome({ queue, filter, filters, onSelect, recent, feedback }) {
  const active = queue?.tickets.filter((ticket) => !ticket.closed_at) || [];
  const visible = filter === "closed" ? queue?.tickets.filter((ticket) => ticket.closed_at) || [] : active;
  const waiting = active.filter((ticket) => !ticket.assigned_to).length;
  const waitingVerb = waiting % 10 === 1 && waiting % 100 !== 11 ? "ждёт" : "ждут";
  const content = { queue, onSelect, recent };
  return <main className="staff-main">
    <header className="staff-page-head">
      <h1>{filter === "closed" ? "Закрытые обращения" : "Очередь обращений"}</h1>
      {queue && filter === "open" && <p>{waiting} {waitingVerb} назначения, {active.length - waiting} в работе</p>}
    </header>
    <div className="staff-mobile-filters">{filters}</div>
    {feedback && <p className="staff-notice" role="alert">{feedback}</p>}
    {!queue && !feedback && <p className="staff-empty" role="status">Загружаем очередь…</p>}
    {queue && (visible.length === 0 ? <p className="staff-empty">{filter === "closed" ? "Закрытых обращений пока нет" : "Активных обращений пока нет"}</p> :
      filter === "closed" ? <QueueSection {...content} title="Архив" tickets={visible} /> : <>
        <QueueSection {...content} title="Срочные" urgent tickets={visible.filter((ticket) => ticket.urgent)} />
        <QueueSection {...content} title="Обычные" tickets={visible.filter((ticket) => !ticket.urgent)} />
      </>)}
  </main>;
}

export default function Queue({ user, onExpired, layoutProps, sessionFeedback }) {
  const [queue, setQueue] = useState(null);
  const [selected, setSelected] = useState(linkedTicket);
  const [recent, setRecent] = useState(null);
  const [snapshot, setSnapshot] = useState(null);
  const [filter, setFilter] = useState("open");
  const [drafts, setDrafts] = useState({});
  const [feedback, setFeedback] = useState("");
  const { busy, guard, run } = useAction();
  const selectedRef = useRef(selected);

  const select = useCallback((id) => {
    if (id === selectedRef.current) return;
    selectedRef.current = id;
    guard.current.version += 1;
    setSnapshot(null);
    setSelected(id);
    if (id) setRecent(id);
    setFeedback("");
  }, [guard]);

  useEffect(() => {
    const sync = () => select(linkedTicket());
    window.addEventListener("popstate", sync);
    return () => window.removeEventListener("popstate", sync);
  }, [select]);

  function openTicket(id) {
    if (busy || id === selectedRef.current) return;
    const url = new URL(location.href);
    url.searchParams.set("ticket", id);
    // Adjacent tickets share one history entry so Back always returns to the queue.
    if (selectedRef.current) history.replaceState(history.state, "", url);
    else history.pushState({ compassQueue: true }, "", url);
    select(id);
  }

  const clearLink = useCallback(() => {
    const url = new URL(location.href);
    url.searchParams.delete("ticket");
    history.replaceState(null, "", url);
    select(null);
  }, [select]);

  function backToQueue() {
    if (history.state?.compassQueue) history.back();
    else clearLink();
  }

  const refresh = useCallback(async (active) => {
    if (guard.current.busy) return;
    const { version } = guard.current;
    const fresh = () => active() && version === guard.current.version;
    try {
      const data = await api("/api/staff/queue");
      if (!fresh()) return;
      setQueue(data);
      if (!selected) return;
      if (!data.tickets.some((ticket) => ticket.id === selected)) {
        clearLink();
        setFeedback("Это обращение больше недоступно.");
        return;
      }
      const latest = await api(ticketPath(selected));
      if (!fresh()) return;
      setSnapshot(latest);
      setFilter(latest.ticket.closed_at ? "closed" : "open");
    } catch (error) {
      if (!fresh()) return;
      if (error.status === 401) onExpired();
      else {
        if (error.status === 404) clearLink();
        setFeedback(error.message);
      }
    }
  }, [clearLink, guard, onExpired, selected]);
  usePolling(refresh, 2200);

  async function onAction(command, payload = {}, after) {
    if (!selected) return;
    await run(async () => {
      setFeedback("");
      try {
        const updated = await api(`${ticketPath(selected)}/${command}`, payload);
        if (selected === selectedRef.current) {
          setSnapshot(updated);
          if (command === "close") setFilter("closed");
        }
        after?.();
        setQueue(await api("/api/staff/queue"));
      } catch (error) {
        if (error.status === 401) onExpired();
        else setFeedback(error.message);
      }
    });
  }

  function setDraft(value) {
    setDrafts((current) => ({
      ...current, [selected]: typeof value === "function" ? value(current[selected] || "") : value,
    }));
  }
  const filters = <QueueFilters filter={filter} onFilter={setFilter} count={queue?.tickets.filter((t) => !t.closed_at).length} />;
  const visible = queue?.tickets.filter((t) => Boolean(t.closed_at) === (filter === "closed")) || [];
  const notice = sessionFeedback || feedback;
  const selectedTicket = queue?.tickets.find((ticket) => ticket.id === selected);
  return <Layout {...layoutProps} variant={selected ? "detail" : "staff"}
    rail={selected ? <DetailRail visible={visible} selected={selected} onSelect={openTicket} onBack={backToQueue} filter={filter} busy={busy} /> : filters}
    mobileBack={selected ? { label: "Очередь", onClick: backToQueue } : undefined}>
    {selected ? snapshot ? <TicketDetail key={selected} snapshot={snapshot} user={user} busy={busy} onAction={onAction}
      feedback={notice} draft={drafts[selected] || ""} setDraft={setDraft} instructions={queue?.instructions || []}
      triage={triageLabel(selectedTicket)} waitNotice={waitNotice(selectedTicket, queue)} /> :
      <main className="staff-main">{notice ? <p className="staff-notice" role="alert">{notice}</p> :
        <p className="staff-empty" role="status">Загружаем обращение…</p>}</main> :
      <QueueHome queue={queue} filter={filter} filters={filters} onSelect={openTicket} recent={recent} feedback={notice} />}
  </Layout>;
}
