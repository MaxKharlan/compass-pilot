import { useCallback, useEffect, useRef, useState } from "react";
import ChatConversation from "./ChatConversation.jsx";
import { Footer, Information } from "./Information.jsx";
import { api, Compose, messagePayload, useAction, usePolling } from "./shared.jsx";
import { Icon, Layout } from "./Chrome.jsx";
import compass from "./assets/compass.webp";
import "./chat.css";

const greeting = "О чём вам хочется поговорить?";

function statusOf(ticket) {
  if (ticket?.closed_at) return "Разговор завершён";
  if (ticket?.first_reply_at) return "Волонтёр в чате";
  if (ticket?.urgent) return "Срочное обращение принято";
  if (ticket?.first_read_at) return "Волонтёр прочитал сообщение";
  return ticket ? "Обращение принято" : "Учебный чат";
}

function QuickChoices({ choices, topic, option, onTopic, onOption, onBack }) {
  const available = topic?.children ?? choices;
  return (
    <div className="quick-panel">
      <div className="quick-head">
        <span>{option ? "Текст можно изменить перед отправкой" :
          topic ? "Что ближе к вашей ситуации?" : "Быстрые варианты"}</span>
        {topic && <button type="button" className="text-button" onClick={onBack}>Назад</button>}
      </div>
      {!option && (
        <div className="quick-buttons">
          {available.map((choice) => (
            <button key={choice.id} type="button" className="quick-choice"
              onClick={() => (topic ? onOption(choice) : onTopic(choice))}>{choice.label}</button>
          ))}
        </div>
      )}
    </div>
  );
}

export default function Chat() {
  const [config, setConfig] = useState({ options: [] });
  const [snapshot, setSnapshot] = useState(null);
  const [text, setText] = useState("");
  const [topic, setTopic] = useState(null);
  const [option, setOption] = useState(null);
  const [feedback, setFeedback] = useState("");
  const [connectionError, setConnectionError] = useState("");
  const pending = useRef(null);
  const input = useRef(null);
  const dialog = useRef(null);
  const { busy, guard, run } = useAction();
  const ticket = snapshot?.ticket;
  const closed = Boolean(ticket?.closed_at);
  const disabled = busy || !snapshot || closed;

  useEffect(() => {
    if (!closed && window.matchMedia("(pointer: fine)").matches && (!location.hash || location.hash === "#chat") && document.activeElement === document.body) {
      input.current?.focus({ preventScroll: true });
    }
  }, [closed]);

  useEffect(() => {
    let active = true;
    api("/api/config").then((data) => {
      if (active) setConfig(data);
    }).catch(() => {});
    return () => { active = false; };
  }, []);

  const refresh = useCallback(async (active) => {
    if (guard.current.busy) return;
    const { version } = guard.current;
    try {
      const latest = await api("/api/chat");
      if (active() && version === guard.current.version) {
        setSnapshot(latest);
        setConnectionError("");
      }
    } catch (error) {
      if (active() && version === guard.current.version) setConnectionError(error.message);
    }
  }, [guard]);
  usePolling(refresh, 2500);

  async function send(path, body, after) {
    if (busy || !snapshot) return;
    await run(async () => {
      setFeedback("");
      try {
        setSnapshot(await api(path, body));
        setConnectionError("");
        after?.();
      } catch (error) {
        setFeedback(error.message);
      }
    });
  }

  function clearDraft(submitted = text) {
    setText((current) => current === submitted ? "" : current);
    setOption(null);
    setTopic(null);
    pending.current = null;
  }

  function onSubmit() {
    if (disabled || !text.trim()) return;
    const payload = messagePayload(pending, text.trim(), { option_id: option?.id ?? null });
    send("/api/chat/message", payload, () => clearDraft(text));
  }

  function back() {
    if (option) {
      if (text === option.prompt) setText("");
      setOption(null);
    } else {
      setTopic(null);
    }
  }

  const chatRail = (
    <div className="chat-identity">
      <div className="chat-identity-copy">
        <h1>Анонимный<br />чат</h1>
        <p><Icon name="lock" size={17} />Можно без имени</p>
      </div>
      <div className="chat-identity-art">
        <img src={compass} width="1254" height="1254" alt="" fetchPriority="high" />
      </div>
    </div>
  );

  const suggestions = !ticket && config.options.length > 0 && (
    <QuickChoices choices={config.options} topic={topic} option={option} onTopic={setTopic}
      onBack={back} onOption={(choice) => {
        setOption(choice);
        setText(choice.prompt);
        input.current?.focus({ preventScroll: true });
      }} />
  );

  return (
    <>
      <Layout variant="chat" rail={chatRail} mobileLabel="Анонимный чат">
        <main className="participant-chat" id="chat">
          <h1 className="chat-mobile-title">Анонимный чат</h1>
          <header className="participant-head">
            <div className="chat-person">
              <span className="chat-person-icon"><Icon name="person" size={23} /></span>
              <div>
                <h2>Дежурный волонтёр</h2>
                <span className={ticket?.urgent && !closed ? "chat-status urgent" : "chat-status"}
                  role="status">{snapshot ? statusOf(ticket) : "Подключение…"}</span>
              </div>
            </div>
            {closed ? (
              <button className="chat-action" type="button" disabled={busy}
                onClick={() => send("/api/chat/reset", {}, clearDraft)}>Начать новый чат</button>
            ) : (
              <button className="chat-action" type="button" disabled={disabled || Boolean(ticket?.urgent)}
                onClick={() => {
                  dialog.current.returnValue = "cancel";
                  dialog.current.showModal();
                }}>
                <Icon name="urgent" size={17} /><span>{ticket?.urgent ? "Срочная помощь запрошена" : "Срочная помощь"}</span>
              </button>
            )}
          </header>
          <ChatConversation messages={snapshot?.messages ?? []}
            greeting={snapshot && !ticket ? greeting : null} suggestions={suggestions}>
            <div className="participant-composer">
              <p className="pilot-note">Тестовый стенд. Используйте вымышленную ситуацию без личных данных.</p>
              <Compose id="chat-text" label="Ваше сообщение" text={text} setText={setText}
                inputRef={input} disabled={closed} busy={busy} awaitingSession={!snapshot} onSend={onSubmit} />
              {(feedback || connectionError) && <p className="form-feedback" role="status">{feedback || connectionError}</p>}
            </div>
          </ChatConversation>
        </main>
      </Layout>
      <Information />
      <Footer />
      <dialog className="urgent-dialog" ref={dialog} aria-labelledby="urgent-title" onClose={() => {
        if (dialog.current.returnValue === "confirm") send("/api/chat/urgent", {});
      }}>
        <form method="dialog">
          <h2 id="urgent-title">Запросить срочную помощь?</h2>
          <p>Обращение поднимется в очереди. Координатор получит уведомление.</p>
          <div className="dialog-actions">
            <button className="button subtle" value="cancel" autoFocus>Отмена</button>
            <button className="button danger" value="confirm">Запросить помощь</button>
          </div>
        </form>
      </dialog>
    </>
  );
}
