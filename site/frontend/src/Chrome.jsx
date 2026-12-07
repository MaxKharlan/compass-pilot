import { useEffect, useRef, useState } from "react";

const paths = {
  clock: <><circle cx="12" cy="12" r="8.3"/><path d="M12 6.8v5.6l3.9 2.4"/></>,
  report: <><path d="M5 19.3h14.2M6.5 15.6v-3m5.4 3V7.5m5.4 8.1v-5.3"/></>,
  download: <><path d="M12 3.8v10m-3.8-3.6L12 14l3.8-3.8M4.6 16v3.7h14.8V16"/></>,
  refresh: <><path d="M19.5 11a7.5 7.5 0 1 0-1.6 5.7M19.5 5.6V11h-5.4"/></>,
  person: <><circle cx="12" cy="8" r="3.3"/><path d="M5 19c.6-3.3 3-5.1 7-5.1s6.4 1.8 7 5.1"/></>,
  lock: <><rect x="5.5" y="10" width="13" height="10" rx="2.4"/><path d="M8.7 10V7.2a3.3 3.3 0 0 1 6.6 0V10m-3.3 4v2"/></>,
  urgent: <><circle cx="12" cy="12" r="9"/><path d="M12 7.6v5.7m0 3h.01"/></>,
  inbox: <><path d="M3.5 13 6.2 5.8h11.6l2.7 7.2v4.3A1.7 1.7 0 0 1 18.8 19H5.2a1.7 1.7 0 0 1-1.7-1.7z"/><path d="M4 13h4.7l1.5 2.2h3.6l1.5-2.2H20"/></>,
  archive: <><rect x="3.6" y="4.8" width="16.8" height="4" rx="1.2"/><path d="M5.4 9v9.4a1 1 0 0 0 1 1h11.2a1 1 0 0 0 1-1V9m-8.2 3.5h3.2"/></>,
  left: <path d="m14.8 5.5-6.5 6.5 6.5 6.5"/>, right: <path d="m9.5 5.5 6.5 6.5-6.5 6.5"/>,
  down: <path d="m6 9.5 6 6 6-6"/>, send: <path d="M12 19V5m-6 6 6-6 6 6"/>,
  flag: <path d="M5.5 20.8V4.6c5-3.2 7.9 3.3 13.1 0v8.3c-5.2 3.3-8.1-3.1-13.1 0"/>,
  message: <path d="M4 4.5h16v12H10l-5 4v-4H4z"/>, check: <path d="m5 12 4.4 4.4L19 7"/>,
  bell: <><path d="M5 16c1.6-1.4 2-3.1 2-6a5 5 0 0 1 10 0c0 2.9.4 4.6 2 6H5Z"/><path d="M10 19a2.3 2.3 0 0 0 4 0"/></>,
  link: <><path d="m9 14 6-6m-4 0 2.5-2.5a4 4 0 1 1 5.7 5.7L17 13.5m-6 2.5-1.5 1.5a4 4 0 0 1-5.7-5.7L7 8.5"/></>,
  sun: <><circle cx="12" cy="12" r="3.9"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M4.9 4.9l1.5 1.5m11.2 11.2 1.5 1.5m0-14.2-1.5 1.5M6.4 17.6l-1.5 1.5"/></>,
  moon: <path d="M20 14.6a8.7 8.7 0 0 1-10.6-11 8.75 8.75 0 1 0 10.6 11Z"/>,
};

export function Icon({ name, size = 20 }) {
  return <svg aria-hidden="true" width={size} height={size} viewBox="0 0 24 24" fill="none"
    stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round">{paths[name]}</svg>;
}

function Mark() {
  return <svg className="compass-mark" aria-hidden="true" viewBox="0 0 40 40" width="33" height="33">
    <path d="M32.5 9.5A16 16 0 1 0 30.4 32" fill="none" stroke="currentColor" strokeWidth="1.5"/>
    <path d="m32 7-8.9 16.2L18.4 20z" fill="var(--needle)"/><path d="m32 7-13.6 13-1-4.2z" fill="#78a6b9"/>
    <path d="m8.1 33 9.3-17.2 1 4.2z" fill="#a4b2bc"/><path d="M8.1 33 18.4 20l4.7 3.2z" fill="currentColor"/>
  </svg>;
}

function BrandMenu({ user, onLogout }) {
  const menu = useRef(null);
  function close() { menu.current.open = false; }
  useEffect(() => {
    function onOutside(event) {
      if (menu.current.open && !menu.current.contains(event.target)) close();
    }
    document.addEventListener("pointerdown", onOutside);
    document.addEventListener("focusin", onOutside);
    return () => {
      document.removeEventListener("pointerdown", onOutside);
      document.removeEventListener("focusin", onOutside);
    };
  }, []);
  return <details className="brand-menu" ref={menu} onKeyDown={event => {
    if (event.key === "Escape") { close(); menu.current.querySelector("summary").focus(); }
  }}>
    <summary title="Меню Compass" aria-label="Меню Compass"><Mark/><span>Compass</span><Icon name="down" size={13}/></summary>
    <nav className="brand-links" aria-label="Разделы Compass" onClick={close}>
      <a href="/#chat">Анонимный чат</a><a href="/#about">О Compass</a><a href="/#topics">О чём поговорить</a>
      <a href="/#team">Команда</a><a href="/#faq">Частые вопросы</a><a href="/qr">QR и ссылка</a>
      <a href="/volunteer">{user ? "Очередь обращений" : "Вход для сотрудников"}</a>
      {user?.role === "coordinator" && <a href="/coordinator">Кабинет координатора</a>}
      {user && onLogout && <button onClick={onLogout} type="button">Выйти</button>}
    </nav>
  </details>;
}

function ThemeSwitch({ theme, onChange }) {
  return <div className="theme-switch" role="group" aria-label="Тема оформления">
    {["light", "dark"].map(value => {
      const label = value === "light" ? "Светлая тема" : "Тёмная тема";
      return <button key={value} type="button" aria-label={label} title={label} aria-pressed={theme === value}
        onClick={() => onChange(value)}><span><Icon name={value === "light" ? "sun" : "moon"} size={19}/></span></button>;
    })}
  </div>;
}

function MobileBack({ link }) {
  const content = <><Icon name="left" size={18}/>{link.label}</>;
  return link.onClick ? <button className="mobile-back" type="button" onClick={link.onClick}>{content}</button>
    : <a className="mobile-back" href={link.href}>{content}</a>;
}

export function Layout({ variant = "utility", rail, railFooter, mobileLabel, mobileBack, user, onLogout, children }) {
  const [theme, setTheme] = useState(() => document.documentElement.dataset.theme);
  useEffect(() => {
    const media = matchMedia("(prefers-color-scheme: dark)");
    function syncTheme() {
      let saved;
      try { saved = localStorage.getItem("compass-theme"); } catch {}
      setTheme(saved === "light" || saved === "dark" ? saved : media.matches ? "dark" : "light");
    }
    media.addEventListener("change", syncTheme);
    window.addEventListener("storage", syncTheme);
    return () => { media.removeEventListener("change", syncTheme); window.removeEventListener("storage", syncTheme); };
  }, []);
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    document.querySelector('meta[name="theme-color"]').content = theme === "dark" ? "#28292c" : "#e7e7e9";
  }, [theme]);
  function choose(value) {
    try { localStorage.setItem("compass-theme", value); } catch {}
    setTheme(value);
  }
  const control = <ThemeSwitch theme={theme} onChange={choose}/>;
  return <div className={`app-shell shell-${variant}`}>
    <a className="skip-link" href="#workspace" onClick={event => {
      event.preventDefault();
      const workspace = document.getElementById("workspace");
      workspace.focus({ preventScroll: true });
      workspace.scrollIntoView({ block: "start" });
    }}>К содержанию</a>
    <header className="shell-mobile">
      {mobileBack ? <MobileBack link={mobileBack}/> : <BrandMenu user={user} onLogout={onLogout}/>}
      <div className="mobile-tools">{mobileLabel && <span className="mobile-status">
        {variant === "chat" && <Icon name="lock" size={14}/>} {mobileLabel}
      </span>}{control}</div>
    </header>
    <aside className="shell-rail">
      <BrandMenu user={user} onLogout={onLogout}/>
      <div className="shell-rail-body">{rail}</div>
      {railFooter}
      <div className="rail-theme"><span>Тема</span>{control}</div>
    </aside>
    <div className="shell-main" id="workspace" tabIndex={-1}>{children}</div>
  </div>;
}
