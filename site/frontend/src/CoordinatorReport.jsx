import { useEffect, useState } from "react";
import { api } from "./shared.jsx";

const HOUR = 3600;
const MOSCOW_OFFSET = 3 * HOUR;
const shifts = [
  { start: 7, label: "07:00–11:00" },
  { start: 11, label: "11:00–15:00" },
  { start: 15, label: "15:00–19:00" },
  { start: 19, label: "19:00–23:00" },
  { start: 22, label: "22:00–02:00 следующего дня" },
];

function localInput(seconds) {
  return new Date((seconds + MOSCOW_OFFSET) * 1000).toISOString().slice(0, 16);
}

function fromMoscow(value) {
  return value ? Date.parse(value + "+03:00") / 1000 : NaN;
}

function initialPeriod() {
  const local = localInput(Date.now() / 1000);
  const hour = Number(local.slice(11, 13));
  const dayStart = fromMoscow(local.slice(0, 10) + "T00:00");
  const shift = shifts.filter(option => option.start <= hour).at(-1) ?? shifts.at(-1);
  const start = dayStart + (hour < 7 ? -24 : 0) * HOUR + shift.start * HOUR;
  return {
    date: localInput(start).slice(0, 10), shift: String(shift.start),
    from: localInput(start), to: localInput(start + 4 * HOUR),
    year: local.slice(0, 4), quarter: String(Math.ceil(Number(local.slice(5, 7)) / 3)),
  };
}

function quarterStart(year, quarter) {
  return Date.UTC(year, (quarter - 1) * 3, 1) / 1000 - MOSCOW_OFFSET;
}

function bounds(period, quarterly) {
  if (quarterly) {
    if (!/^\d{4}$/.test(period.year) || Number(period.year) < 1971) return [];
    return [quarterStart(Number(period.year), Number(period.quarter)),
      quarterStart(Number(period.year), Number(period.quarter) + 1)];
  }
  if (period.shift === "custom") return [fromMoscow(period.from), fromMoscow(period.to)];
  const start = fromMoscow(period.date + "T00:00") + Number(period.shift) * HOUR;
  return [start, start + 4 * HOUR];
}

const formatter = new Intl.DateTimeFormat("ru-RU", {
  timeZone: "Etc/GMT-3", dateStyle: "short", timeStyle: "short",
});
const percent = new Intl.NumberFormat("ru-RU", { style: "percent", maximumFractionDigits: 1 });
const stamp = seconds => formatter.format(new Date(seconds * 1000));
const method = [
  "Период определяется по времени поступления. Срочными считаются обращения, которые хотя бы раз отметил участник или сотрудник.",
  "Срок считают от поступления до первого прочтения или ответа волонтёра, в том числе после конца периода. Если действия ещё не было, время ожидания считают до закрытия обращения или до момента расчёта.",
  "Проценты за 10 минут рассчитаны от всех срочных обращений. Обращение без прочтения или ответа также попадает в строку «Ждали больше часа», если ожидание превысило час.",
];

const measures = [
  { label: "За 10 минут включительно", read: "read_within_10m", reply: "reply_within_10m" },
  { label: "Ждали больше часа", read: "read_over_1h", reply: "reply_over_1h" },
  { label: "Без отметки на момент расчёта", read: "unread", reply: "unanswered" },
];

function downloadQuarter(report) {
  const localStart = localInput(report.start);
  const quarter = Math.ceil(Number(localStart.slice(5, 7)) / 3);
  const period = localStart.slice(0, 4) + "-Q" + quarter;
  const rows = [
    ["Compass", "Квартальный отчёт для донора о сроках помощи"],
    ["Квартал", period],
    ["Часовой пояс", "Москва (UTC+03:00)"],
    ["Начало периода включительно", stamp(report.start)],
    ["Конец периода исключительно", stamp(report.end)],
    ["Данные на", stamp(report.as_of)],
    ["Поступило обращений", report.total],
    ["Из них срочных", report.urgent],
    [],
    ["Срочные обращения", "Первое прочтение", "Первый ответ"],
    ...measures.map(row => [row.label, report[row.read], report[row.reply]]),
    ["Доля от всех срочных за 10 минут", ...["read_within_10m", "reply_within_10m"].map(key =>
      report.urgent ? percent.format(report[key] / report.urgent) : "")],
    [],
    ...method.map(line => ["Методика", line]),
  ];
  const csv = rows.map(row => row.map(cell => '"' + String(cell).replaceAll('"', '""') + '"').join(";")).join("\r\n");
  const url = URL.createObjectURL(new Blob(["\uFEFF", csv, "\r\n"], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = `compass-${period}.csv`;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function ReportResult({ start, end, quarterly, onExpired }) {
  const [report, setReport] = useState(null);
  const [error, setError] = useState("");
  const [requestNumber, setRequestNumber] = useState(0);
  useEffect(() => {
    let active = true;
    api(`/api/coordinator/report?start=${start}&end=${end}`).then(result => {
      if (active) setReport(result);
    }).catch(problem => {
      if (!active) return;
      if (problem.status === 401) onExpired();
      else setError(problem.message);
    });
    return () => { active = false; };
  }, [start, end, requestNumber, onExpired]);

  function refresh() {
    setReport(null);
    setError("");
    setRequestNumber(n => n + 1);
  }

  if (error) return <div><p className="staff-notice" role="alert">{error}</p>
    <button className="staff-button" onClick={refresh}>Повторить запрос</button></div>;
  if (!report) return <p className="staff-empty" role="status">Загружаем отчёт…</p>;
  return <section className="coordinator-results" aria-label="Результаты за период">
    <div className="coordinator-result-head">
      <div>
        <h2>Срочные обращения</h2>
        <p className="coordinator-count"><strong>{report.urgent}</strong> из {report.total} поступивших</p>
      </div>
      {quarterly && <button className="staff-button" onClick={() => downloadQuarter(report)}>Скачать CSV</button>}
    </div>
    {!report.urgent && <p className="coordinator-empty">{report.total
      ? "Среди поступивших обращений нет помеченных срочными." : "За этот период обращений не поступало."}</p>}
    <table className="coordinator-metrics">
      <caption className="sr-only">Сроки прочтения и первого ответа по срочным обращениям</caption>
      <thead><tr><th scope="col">Срок</th><th scope="col">Прочтение</th><th scope="col">Первый ответ</th></tr></thead>
      <tbody>{measures.map((row, i) => <tr key={row.read}>
        <th scope="row">{row.label}</th>
        {[row.read, row.reply].map(key => <td key={key}>{report[key]}
          {i === 0 && report.urgent > 0 && <small>{percent.format(report[key] / report.urgent)}</small>}
        </td>)}
      </tr>)}</tbody>
    </table>
    <div className="coordinator-asof">
      <span>Данные на {stamp(report.as_of)} МСК</span>
      <button className="staff-button" onClick={refresh}>Обновить</button>
    </div>
    <details className="coordinator-method"><summary>Как считаются показатели</summary>
      {method.map(line => <p key={line}>{line}</p>)}
    </details>
  </section>;
}

export default function CoordinatorReport({ quarterly, onExpired }) {
  const [period, setPeriod] = useState(initialPeriod);
  function set(key, value) {
    setPeriod(previous => {
      if (key === "shift" && value === "custom" && previous.date) {
        const [from, to] = bounds(previous, false);
        return { ...previous, shift: value, from: localInput(from), to: localInput(to) };
      }
      return { ...previous, [key]: value };
    });
  }
  const [start, end] = bounds(period, quarterly);
  let error = "";
  if (!Number.isFinite(start) || !Number.isFinite(end)) error = quarterly ? "Введите год из четырёх цифр, начиная с 1971." : "Укажите даты и время смены.";
  else if (start >= end) error = "Конец смены должен быть позже начала.";
  else if (end - start > 93 * 24 * HOUR) error = "Выберите период не длиннее 93 дней.";

  return <section className="coordinator-report">
    <h2>{quarterly ? "Квартальный отчёт для донора" : "Сводка по смене"}</h2>
    <p className="coordinator-zone">Московское время (UTC+03:00)</p>
    <div className="coordinator-fields">
      {quarterly ? <>
        <label>Год<input type="number" value={period.year} min="1971" max="9999"
          onChange={event => set("year", event.target.value)}/></label>
        <div className="coordinator-field"><label htmlFor="report-quarter">Квартал</label>
        <select id="report-quarter" value={period.quarter} onChange={event => set("quarter", event.target.value)}>
          <option value="1">I · январь — март</option><option value="2">II · апрель — июнь</option>
          <option value="3">III · июль — сентябрь</option><option value="4">IV · октябрь — декабрь</option>
        </select></div>
      </> : <>
        <div className="coordinator-field"><label htmlFor="report-shift">Смена</label>
        <select id="report-shift" value={period.shift} onChange={event => set("shift", event.target.value)}>
          {shifts.map(option => <option key={option.start} value={option.start}>{option.label}</option>)}
          <option value="custom">Свой интервал</option>
        </select></div>
        {period.shift === "custom" ? <>
          <label>Начало смены<input type="datetime-local" value={period.from} onChange={event => set("from", event.target.value)}/></label>
          <label>Конец смены<input type="datetime-local" value={period.to} onChange={event => set("to", event.target.value)}/></label>
        </> : <label>Дата начала смены<input type="date" value={period.date} onChange={event => set("date", event.target.value)}/></label>}
      </>}
    </div>
    {error ? <p className="staff-notice" role="alert">{error}</p> :
      <ReportResult key={start + "-" + end} start={start} end={end} quarterly={quarterly} onExpired={onExpired}/>}
  </section>;
}
