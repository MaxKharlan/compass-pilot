import { useRef, useState } from "react";
import { Messages } from "./shared.jsx";

const minimumHeight = 150;
const maximumHeight = 1000;
const keyboardStep = 24;

export default function ChatConversation({ messages, greeting, background, children }) {
  const viewport = useRef(null);
  const pointer = useRef(null);
  const [height, setHeight] = useState(null);

  function resize(value) {
    setHeight(Math.max(minimumHeight, Math.min(maximumHeight, Math.round(value))));
  }

  function start(event) {
    if (!event.isPrimary || event.button !== 0) return;
    pointer.current = {
      id: event.pointerId,
      startY: event.clientY,
      startHeight: viewport.current.clientHeight,
    };
    event.currentTarget.setPointerCapture(event.pointerId);
  }

  function move(event) {
    const drag = pointer.current;
    if (drag?.id === event.pointerId) resize(drag.startHeight + event.clientY - drag.startY);
  }

  function stop(event) {
    if (pointer.current?.id === event.pointerId) pointer.current = null;
  }

  function resizeByKey(event) {
    const current = viewport.current.clientHeight;
    const heights = {
      ArrowDown: current + keyboardStep,
      ArrowUp: current - keyboardStep,
      Home: minimumHeight,
      End: maximumHeight,
    };
    if (!Object.hasOwn(heights, event.key)) return;
    event.preventDefault();
    resize(heights[event.key]);
  }

  return (
    <>
      <div className="chat-viewport" ref={viewport} id="chat-viewport"
        style={height === null ? undefined : { "--chat-height": `${height}px` }}>
        <div className="background-copy" aria-hidden="true">
          {background.slice(0, 4).map((line, index) => <span key={index}>{line}</span>)}
        </div>
        <Messages messages={messages} ownSender="guest" greeting={greeting} className="conversation" />
      </div>
      {children}
      <div className="chat-resize" role="separator" aria-label="Высота чата"
        aria-orientation="horizontal" aria-controls="chat-viewport"
        aria-valuemin={minimumHeight} aria-valuemax={maximumHeight}
        aria-valuenow={height ?? undefined} aria-valuetext={height === null ? "Автоматическая высота" : undefined}
        title="Потяните, чтобы изменить высоту чата" tabIndex={0}
        onPointerDown={start} onPointerMove={move} onPointerUp={stop}
        onPointerCancel={stop} onLostPointerCapture={stop} onKeyDown={resizeByKey}>
        <span aria-hidden="true" />
      </div>
    </>
  );
}
