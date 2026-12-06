import { useLayoutEffect, useRef } from "react";
import { Compose, messagePayload, timeLabel } from "./shared.jsx";
import { Icon } from "./Chrome.jsx";

const dateFormat = new Intl.DateTimeFormat("ru-RU", { day: "numeric", month: "long", year: "numeric" });
function dayLabel(seconds) {
  const date = new Date(seconds * 1000);
  return date.toDateString() === new Date().toDateString() ? "Сегодня" : dateFormat.format(date);
}

function Transcript({ ticket, messages, own }) {
  const panel = useRef(null);
  const follow = useRef(true);
  const latest = messages.at(-1);
  const singleDay = messages.length > 0 && dayLabel(messages[0].sent_at) === dayLabel(latest.sent_at);
  useLayoutEffect(() => {
    if (follow.current && panel.current) panel.current.scrollTop = panel.current.scrollHeight;
  }, [latest?.id]);
  return <section className="staff-transcript" aria-label="Переписка">
    <div className="staff-transcript-heading"><h2>Переписка</h2>{singleDay && <span>{dayLabel(latest.sent_at)}</span>}</div>
    {messages.length === 0 ? <p className="staff-empty">{ticket.urgent ? "Участник запросил срочную помощь. Сообщений пока нет." : "Сообщений пока нет"}</p> :
      <ol ref={panel} className="staff-messages" tabIndex={0} aria-label="Сообщения"
        onScroll={({ currentTarget: el }) => { follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 50; }}>
        {messages.map((m) => <li key={m.id}>
          <div><strong className={m.sender === "volunteer" ? "staff-author" : ""}>{m.sender === "guest" ? "Участник" : own ? "Вы" : "Волонтёр"}</strong>
            <time dateTime={new Date(m.sent_at * 1000).toISOString()}>{!singleDay && `${dayLabel(m.sent_at)}, `}{timeLabel(m.sent_at)}</time></div>
          <p>{m.body}</p>
        </li>)}
      </ol>}
  </section>;
}

export default function TicketDetail({ snapshot, user, busy, onAction, instructions, draft, setDraft, feedback, triage, waitNotice }) {
  const pending = useRef(null);
  const { ticket, messages } = snapshot;
  const own = ticket.assigned_to === user.username;
  const open = !ticket.closed_at;
  const needsUrgentReply = Boolean(ticket.urgent && !ticket.first_reply_at);
  const status = !open ? "Закрыто" : !ticket.assigned_to ? "Ожидает" : own ? "В работе" : `В работе у ${ticket.assigned_to}`;
  const hasDetails = Boolean(ticket.topic || ticket.first_read_at || ticket.first_reply_at || instructions.length);
  function send() {
    if (busy || !draft.trim()) return;
    onAction("message", messagePayload(pending, draft.trim()), () => {
      pending.current = null;
      setDraft((current) => current === draft ? "" : current);
    });
  }

  return <main className="staff-main staff-detail">
    <header className="staff-case-head">
      <div><h1>Обращение № {ticket.id}</h1><p className="staff-case-status">{status}</p>
        {triage && <p className="staff-triage">{triage}</p>}</div>
      <label className={`staff-priority${ticket.urgent ? " is-urgent" : ""}`}>
        <Icon name="flag" size={16} />
        <select aria-label="Приоритет обращения" value={ticket.urgent ? "urgent" : "normal"}
          disabled={busy || !open || !own}
          onChange={(e) => onAction("priority", { urgent: e.target.value === "urgent" })}>
          <option value="normal">Обычный приоритет</option><option value="urgent">Срочный приоритет</option>
        </select>
        {open && own && <Icon name="down" size={13} />}
      </label>
    </header>
    {feedback && <p className="staff-notice" role="alert">{feedback}</p>}
    {waitNotice && <p className="staff-notice">{waitNotice}</p>}
    {open && (!ticket.assigned_to || (own && !ticket.first_read_at)) && <div className="staff-case-actions">
      {!ticket.assigned_to ? <button type="button" className="staff-button staff-primary" disabled={busy} onClick={() => onAction("take")}>Взять в работу</button> :
        <button type="button" className="staff-button" disabled={busy} onClick={() => onAction("read")}><Icon name="check" size={16} />Отметить прочтение</button>}
    </div>}
    <Transcript ticket={ticket} messages={messages} own={own} />
    {open && own && <div className="staff-draft">
      <label htmlFor="reply-text">Ваш ответ</label>
      <Compose id="reply-text" label="Ответ участнику" text={draft} setText={setDraft} busy={busy} onSend={send} />
    </div>}
    {(hasDetails || (open && own && ticket.first_read_at)) && <details className="staff-case-more">
      <summary>Сведения об обращении</summary>
      <div>
        {ticket.topic && <p>{ticket.topic}</p>}
        {ticket.first_read_at && <p>Первое прочтение в {timeLabel(ticket.first_read_at)}</p>}
        {ticket.first_reply_at && <p>Первый ответ в {timeLabel(ticket.first_reply_at)}</p>}
        {instructions.length > 0 && <details><summary>Инструкция волонтёра</summary><ol>{instructions.map((line,i) => <li key={i}>{line}</li>)}</ol></details>}
        {open && own && Boolean(ticket.first_read_at) && <>
          {needsUrgentReply && <p id="close-reason">Чтобы завершить срочное обращение, сначала ответьте участнику.</p>}
          <button type="button" className="staff-button" disabled={busy || needsUrgentReply}
            aria-describedby={needsUrgentReply ? "close-reason" : undefined}
            onClick={() => onAction("close")}>Завершить обращение</button>
        </>}
      </div>
    </details>}
  </main>;
}
