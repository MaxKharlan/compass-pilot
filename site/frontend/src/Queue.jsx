import { useCallback, useEffect, useRef, useState } from "react";
import { api, Compose, duration, messagePayload, Messages, timeLabel, useAction, usePolling } from "./shared.jsx";

const ticketPath = (id) => `/api/staff/tickets/${id}`;

function TicketList({ queue, selected, filter, onSelect, onFilter, busy }) {
  const active = queue.tickets.filter((ticket) => !ticket.closed_at);
  const visible = queue.tickets.filter((ticket) => Boolean(ticket.closed_at) === (filter === "closed"));
  const waiting = active.filter((ticket) =>
    !ticket.first_read_at && queue.now - ticket.created_at >= queue.alert_seconds).length;

  return (
    <>
      <dl className="summary" aria-label="Активные обращения">
        <div><dt>В очереди</dt><dd>{active.filter((ticket) => !ticket.assigned_to).length}</dd></div>
        <div><dt>Срочные</dt><dd className="critical">{active.filter((ticket) => ticket.urgent).length}</dd></div>
        <div><dt>Долго ждут</dt><dd>{waiting}</dd></div>
      </dl>
      <section className="queue-panel" aria-labelledby="queue-title">
        <header className="queue-header">
          <h2 id="queue-title">Обращения</h2>
          <select aria-label="Показать обращения" value={filter} disabled={busy}
            onChange={(event) => onFilter(event.target.value)}>
            <option value="open">Активные</option>
            <option value="closed">Закрытые</option>
          </select>
        </header>
        <div className="ticket-list">
          {visible.length === 0 && <p className="empty-state">Здесь пока нет обращений.</p>}
          {visible.map((ticket) => {
            const age = queue.now - ticket.created_at;
            const overdue = !ticket.closed_at && !ticket.first_read_at && age >= queue.alert_seconds;
            const timing = ticket.closed_at ? `Закрыто в ${timeLabel(ticket.closed_at)}` :
              ticket.first_read_at ? `Прочитано в ${timeLabel(ticket.first_read_at)}` : duration(age);
            return (
              <button key={ticket.id} type="button" className="ticket-item" aria-pressed={selected === ticket.id}
                disabled={busy} onClick={() => onSelect(ticket.id)}>
                <span className="ticket-topline"><strong>Обращение #{ticket.id}</strong><time>{timing}</time></span>
                <span className="ticket-preview">{ticket.preview ?? ticket.topic ?? "Запрошена срочная поддержка"}</span>
                <span className="ticket-tags">
                  {ticket.rag_state && <span className="badge">
                    {ticket.rag_level ? `Оценка RAG · ${ticket.rag_level}/4` :
                      ticket.rag_state === "pending" ? "RAG оценивает" : "Нужна оценка волонтёра"}
                  </span>}
                  {Boolean(ticket.urgent) && <span className="badge critical">Срочно</span>}
                  {overdue && <span className="badge wait">
                    {age >= queue.target_seconds ? "Срок прочтения истёк" : "Долго ждёт"}
                  </span>}
                  {!ticket.closed_at && ticket.assigned_to && <span className="badge">В работе</span>}
                </span>
              </button>
            );
          })}
        </div>
      </section>
    </>
  );
}

function TicketDetail({ snapshot, user, busy, onAction, instructions }) {
  const [draft, setDraft] = useState("");
  const pending = useRef(null);
  const { ticket, messages } = snapshot;
  const own = ticket.assigned_to === user.username;
  const open = !ticket.closed_at;
  const meta = [
    ticket.topic, ticket.urgent ? "Срочное" : null,
    ticket.first_read_at ? `Прочитано в ${timeLabel(ticket.first_read_at)}` : null,
    ticket.first_reply_at ? `Ответ в ${timeLabel(ticket.first_reply_at)}` : null,
    ticket.closed_at ? "Закрыто" : null,
    open && ticket.assigned_to && !own ? `В работе у ${ticket.assigned_to}` : null,
  ].filter(Boolean);

  function send() {
    if (busy || !draft.trim()) return;
    onAction("message", messagePayload(pending, draft.trim()), () => {
      pending.current = null;
      setDraft((current) => current === draft ? "" : current);
    });
  }

  return (
    <div>
      <div className="detail-header">
        <div><h2>Обращение #{ticket.id}</h2><div className="muted">{meta.join(" · ")}</div></div>
        <div className="detail-actions">
          {open && !ticket.assigned_to && <button className="button compact primary" disabled={busy}
            onClick={() => onAction("take")}>Взять в работу</button>}
          {open && own && <>
            {!ticket.first_read_at && <button className="button compact primary" disabled={busy}
              onClick={() => onAction("read")}>Отметить прочтение</button>}
            <button className={`button compact ${ticket.urgent ? "subtle" : "danger"}`} disabled={busy}
              onClick={() => onAction("priority", { urgent: !ticket.urgent })}>
              {ticket.urgent ? "Обычный приоритет" : "Пометить срочным"}
            </button>
            {Boolean(ticket.first_read_at) && <button className="button compact subtle" disabled={busy}
              onClick={() => onAction("close")}>Завершить</button>}
          </>}
        </div>
      </div>
      <Messages messages={messages} ownSender="volunteer" className="detail-conversation"
        greeting={!messages.length && ticket.urgent ? "Пользователь запросил срочную поддержку. Сообщение пока не добавлено." : ""} />
      <div className="detail-footer">
        {open && own && <Compose id="reply-text" label="Ответ пользователю" text={draft}
          setText={setDraft} busy={busy} onSend={send} />}
        <details>
          <summary>Инструкция волонтёра</summary>
          <ol>{instructions.map((line, index) => <li key={index}>{line}</li>)}</ol>
        </details>
      </div>
    </div>
  );
}

function linkedTicket() {
  const id = Number(new URLSearchParams(location.search).get("ticket"));
  return Number.isSafeInteger(id) && id > 0 ? id : null;
}

export default function Queue({ user, onExpired }) {
  const [queue, setQueue] = useState(null);
  const [selected, setSelected] = useState(linkedTicket);
  const [snapshot, setSnapshot] = useState(null);
  const [filter, setFilter] = useState("open");
  const [feedback, setFeedback] = useState("");
  const { busy, guard, run } = useAction();
  const detail = useRef(null);
  const scrollToDetail = useRef(false);
  const snapshotId = snapshot?.ticket.id;

  useEffect(() => {
    if (snapshotId && scrollToDetail.current) {
      scrollToDetail.current = false;
      if (matchMedia("(max-width: 680px)").matches) detail.current?.scrollIntoView({ block: "start" });
    }
  }, [snapshotId]);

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
        setSelected(null);
        setSnapshot(null);
        return;
      }
      const latest = await api(ticketPath(selected));
      if (!fresh()) return;
      setSnapshot(latest);
      setFilter(latest.ticket.closed_at ? "closed" : "open");
    } catch (error) {
      if (!fresh()) return;
      if (error.status === 401) onExpired();
      else if (error.status === 404) {
        setSelected(null);
        setSnapshot(null);
      }
      setFeedback(error.message);
    }
  }, [guard, onExpired, selected]);
  usePolling(refresh, 2200);

  function changeSelection(id) {
    if (id === selected) return;
    guard.current.version += 1;
    setSnapshot(null);
    setSelected(id);
  }

  async function onAction(command, payload = {}, after) {
    if (!selected) return;
    await run(async () => {
      setFeedback("");
      try {
        const updated = await api(`${ticketPath(selected)}/${command}`, payload);
        setSnapshot(updated);
        if (command === "close") setFilter("closed");
        after?.();
        setQueue(await api("/api/staff/queue"));
      } catch (error) {
        if (error.status === 401) onExpired();
        else setFeedback(error.message);
      }
    });
  }

  return (
    <>
      <div className="staff-intro">
        <div><h1>Очередь обращений</h1><p>Кабинет волонтёра</p></div>
        <a className="button subtle" href="/qr">QR для участников</a>
      </div>
      {feedback && <p className="staff-feedback" role="status">{feedback}</p>}
      {queue && (
        <div className="workspace">
          <TicketList queue={queue} selected={selected} filter={filter} busy={busy}
            onFilter={(value) => {
              setFilter(value);
              changeSelection(null);
            }}
            onSelect={(id) => {
              scrollToDetail.current = true;
              changeSelection(id);
            }} />
          <section className="detail-panel" aria-label="Выбранное обращение" ref={detail}>
            {snapshot ? <TicketDetail key={snapshot.ticket.id} snapshot={snapshot} user={user}
              busy={busy} onAction={onAction} instructions={queue.instructions} /> :
              <div className="detail-empty">{selected ? "Загрузка обращения…" : "Выберите обращение, чтобы открыть переписку."}</div>}
          </section>
        </div>
      )}
    </>
  );
}
