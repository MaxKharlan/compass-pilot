import { Fragment, useEffect, useLayoutEffect, useRef, useState } from "react";

import { Icon } from "./Chrome.jsx";

export async function api(path, payload) {
  const options = { cache: "no-store" };
  if (payload !== undefined) {
    options.method = "POST";
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(payload);
  }
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new Error("Соединение прервалось. Проверьте сеть и попробуйте снова.");
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const message = typeof data.detail === "string" ? data.detail : "Действие не удалось. Попробуйте снова.";
    const error = new Error(message);
    error.status = response.status;
    throw error;
  }
  return data;
}

export function usePolling(refresh, delay, enabled = true) {
  useEffect(() => {
    if (!enabled) return;
    let active = true;
    let timer;
    async function tick() {
      await refresh(() => active);
      if (active) timer = window.setTimeout(tick, delay);
    }
    tick();
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [refresh, delay, enabled]);
}

export function useAction() {
  const guard = useRef({ busy: false, version: 0 });
  const [busy, setBusy] = useState(false);

  async function run(action) {
    if (guard.current.busy) return;
    guard.current.busy = true;
    guard.current.version += 1;
    setBusy(true);
    try {
      return await action();
    } finally {
      guard.current.busy = false;
      setBusy(false);
    }
  }

  return { busy, guard, run };
}

export function messagePayload(pending, body, metadata = {}) {
  const previous = pending.current;
  const same = previous?.body === body &&
    Object.entries(metadata).every(([key, value]) => previous[key] === value);
  if (!same) {
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    const requestId = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
    pending.current = { ...metadata, body, request_id: requestId };
  }
  return pending.current;
}

const clock = new Intl.DateTimeFormat("ru", { hour: "2-digit", minute: "2-digit" });
export const timeLabel = (seconds) => clock.format(seconds * 1000);

export function duration(seconds) {
  const value = Math.max(0, seconds);
  const minutes = Math.floor(value / 60);
  if (minutes === 0) return `${value} с`;
  if (minutes < 60) return `${minutes} мин ${value % 60} с`;
  return `${Math.floor(minutes / 60)} ч ${minutes % 60} мин`;
}

const dateFormat = new Intl.DateTimeFormat("ru", { day: "numeric", month: "long", year: "numeric" });

function dayLabel(seconds) {
  const date = new Date(seconds * 1000);
  return date.toDateString() === new Date().toDateString() ? "Сегодня" : dateFormat.format(date);
}

export function Messages({ messages, ownSender, className, greeting }) {
  const container = useRef(null);
  const bottom = useRef(true);
  useLayoutEffect(() => {
    if (bottom.current) container.current.scrollTop = container.current.scrollHeight;
  }, [messages.at(-1)?.id]);

  function trackScroll(event) {
    const { scrollHeight, scrollTop, clientHeight } = event.currentTarget;
    bottom.current = scrollHeight - scrollTop - clientHeight < 60;
  }

  return (
    <div className={className} ref={container} onScroll={trackScroll}
      tabIndex={0} aria-label="Переписка">
      <div className="message-stack" role="log" aria-label="Сообщения" aria-live="polite">
        {greeting && <div className="message-row"><div className="bubble welcome">{greeting}</div></div>}
        {messages.map((message, index) => {
          const own = message.sender === ownSender;
          const date = dayLabel(message.sent_at);
          return <Fragment key={message.id}>
            {(!index || dayLabel(messages[index - 1].sent_at) !== date) && <div className="message-date">{date}</div>}
            <div className={`message-row${own ? " own" : ""}`}>
              <div className="bubble">{message.body}</div>
              <div className="message-meta"><span>{own ? "Вы" : message.sender === "guest" ? "Участник" : "Волонтёр"}</span>
                <time className="timestamp" dateTime={new Date(message.sent_at * 1000).toISOString()}>{timeLabel(message.sent_at)}</time>
              </div>
            </div>
          </Fragment>;
        })}
      </div>
    </div>
  );
}

export function Compose({ id, label, text, setText, disabled, busy, awaitingSession, onSend, inputRef }) {
  const localInput = useRef(null);
  const fieldRef = inputRef ?? localInput;
  const canSend = !disabled && !busy && !awaitingSession && Boolean(text.trim());

  function handleEnter(event) {
    if (event.key !== "Enter" || event.nativeEvent.isComposing || event.keyCode === 229) return;
    event.preventDefault();
    if (event.ctrlKey) {
      const field = event.currentTarget;
      const { selectionStart, selectionEnd, value, maxLength } = field;
      if (value.length - (selectionEnd - selectionStart) < maxLength) {
        field.setRangeText("\n", selectionStart, selectionEnd, "end");
        setText(field.value);
      }
    } else if (!event.repeat && canSend) {
      onSend();
    }
  }

  return (
    <form className="compose" onSubmit={(event) => {
      event.preventDefault();
      if (canSend) {
        fieldRef.current?.focus({ preventScroll: true });
        onSend();
      }
    }}>
      <label className="sr-only" htmlFor={id}>{label}</label>
      <textarea id={id} ref={fieldRef} rows={1} maxLength={4000} value={text}
        disabled={disabled} enterKeyHint="send" onChange={(event) => setText(event.target.value)}
        onKeyDown={handleEnter} placeholder={id === "chat-text" ? "Сообщение" : "Ваш ответ"} />
      <button className="button primary" type="submit" aria-label="Отправить" disabled={!canSend} onMouseDown={(event) => event.preventDefault()}>
        <span className="send-label">Отправить</span><Icon name="send" size={20}/>
      </button>
    </form>
  );
}
