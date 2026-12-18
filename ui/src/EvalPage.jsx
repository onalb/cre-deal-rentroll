import { useEffect, useRef, useState } from "react";
import { runBrief } from "./runBrief.js";

const FILE_NAME = "La Cordoba Rent Roll 04-20-21 (2) 164.xlsx";

function meanStd(stats) {
  if (!stats || stats.n === 0 || stats.mean == null) return "—";
  const sd = stats.stdev == null ? 0 : Number(stats.stdev);
  return `${Number(stats.mean).toFixed(2)} ±${sd.toFixed(2)}`;
}

function scoreText(value) {
  return value == null ? "—" : String(value);
}

function ratio(passed, runs) {
  if (!runs) return "—";
  return `${passed ?? 0}/${runs}`;
}

function accuracyText(value) {
  if (value === true) return "pass";
  if (value === false) return "miss";
  return "—";
}

function planText(row) {
  const check = row.plan_check;
  if (!check || check.ok == null) return "—";
  return check.detail || (check.ok ? "pass" : "miss");
}

function toolCompare(row) {
  const tools = row.tool_calls?.tools;
  if (tools?.length) {
    return tools.map((tool) => `${tool.name} ${tool.got}/${tool.need}`).join(" · ");
  }
  const tc = row.tool_calls;
  if (!tc || tc.budget == null) return "—";
  return `${tc.used}/${tc.budget}`;
}

function toolCallText(row) {
  const tc = row.tool_calls;
  if (!tc || tc.budget == null) return "—";
  const compared = toolCompare(row);
  const bits = [compared];
  if (tc.extra?.length) bits.push(`Extra: ${tc.extra.join(", ")}.`);
  if (tc.missing?.length) bits.push(`Missing: ${tc.missing.join(", ")}.`);
  if (tc.forbidden_used?.length) bits.push(`Off the path: ${tc.forbidden_used.join(", ")}.`);
  return bits.join(" ");
}

function toolsLine(row) {
  const counts = row.tool_calls?.counts || {};
  const names = Object.keys(counts);
  if (!names.length) return "—";
  return names.map((name) => `${name} ×${counts[name]}`).join(" · ");
}

function factsLine(facts) {
  if (!facts?.length) return "—";
  return facts.map((fact) => `${fact.label} ${fact.hit ? "hit" : "miss"}`).join(" · ");
}

function tokenText(row) {
  if (row.tokens_in == null || row.tokens_out == null) return "in/out unknown";
  return `in ${row.tokens_in} · out ${row.tokens_out}`;
}

function timeText(row) {
  if (row.elapsed_s == null) return "—";
  return `${Number(row.elapsed_s).toFixed(1)}s`;
}

function mergeRows(cases, summary) {
  const scores = new Map(summary.map((row) => [row.id, row]));
  if (!cases.length) return summary.map((row) => ({ query: "", ...row }));
  const ids = new Set(cases.map((row) => row.id));
  const merged = cases.map((row) => ({
    ...(scores.get(row.id) || {}),
    id: row.id,
    query: row.query,
    best_calls: row.best_calls || {},
    forbidden_tools: row.forbidden_tools || [],
    expect_plan: row.expect_plan || "",
  }));
  for (const row of summary) {
    if (!ids.has(row.id)) merged.push({ query: "", ...row });
  }
  return merged;
}

function toolExpectLines(best) {
  return Object.entries(best || {}).map(([name, count]) => `${name} ×${count}`);
}

function ExpectBody({ row, kind }) {
  if (kind === "plan") {
    return <p>{row.expect_plan || "—"}</p>;
  }
  const lines = toolExpectLines(row.best_calls);
  const banned = row.forbidden_tools || [];
  return (
    <>
      {lines.length ? (
        <ul>
          {lines.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      ) : (
        <p>—</p>
      )}
      {banned.length ? <p>Off the path: {banned.join(", ")}.</p> : null}
    </>
  );
}

function ExpectTip({ tipId, label, open, onOpen, onClose, align, children }) {
  const nameRef = useRef(null);
  const closeRef = useRef(null);

  useEffect(() => {
    if (open) closeRef.current?.focus();
  }, [open]);

  function close() {
    onClose();
    nameRef.current?.focus();
  }

  return (
    <span className="case-anchor">
      <button
        ref={nameRef}
        type="button"
        className="case-name"
        aria-expanded={open}
        aria-controls={open ? tipId : undefined}
        onClick={() => (open ? close() : onOpen())}
      >
        {label}
      </button>
      {open && (
        <div
          id={tipId}
          className={align === "end" ? "case-tip case-tip-end" : "case-tip"}
          role="dialog"
          aria-label={typeof label === "string" ? label : "Expected"}
        >
          {children}
          <button ref={closeRef} type="button" className="case-tip-close" onClick={close}>
            Close
          </button>
        </div>
      )}
    </span>
  );
}

function CaseCell({ row, open, onOpen, onClose }) {
  const nameRef = useRef(null);
  const closeRef = useRef(null);

  useEffect(() => {
    if (open) closeRef.current?.focus();
  }, [open]);

  function close() {
    onClose();
    nameRef.current?.focus();
  }

  return (
    <td className={open ? "case-open" : undefined}>
      <span className="case-anchor">
        <button
          ref={nameRef}
          type="button"
          className="case-name"
          aria-expanded={open}
          aria-controls={open ? `case-tip-${row.id}` : undefined}
          disabled={!row.query}
          onClick={() => (open ? close() : onOpen(row.id))}
        >
          {row.id}
        </button>
        {open && (
          <div
            id={`case-tip-${row.id}`}
            className="case-tip"
            role="dialog"
            aria-label={`${row.id} user prompt`}
          >
            <p>{row.query}</p>
            <button ref={closeRef} type="button" className="case-tip-close" onClick={close}>
              Close
            </button>
          </div>
        )}
      </span>
    </td>
  );
}

function RunRecord({ row }) {
  const brief = runBrief(row);
  return (
    <table className="run-record">
      <tbody>
        <tr>
          <th>Summary</th>
          <td>
            <p>
              <strong>Went well.</strong> {brief.well}
            </p>
            <p>
              <strong>Went wrong.</strong> {brief.wrong}
            </p>
            {brief.scores.map((line) => (
              <p key={line}>{line}</p>
            ))}
          </td>
        </tr>
        <tr>
          <th>Prompt</th>
          <td>{row.prompt || "—"}</td>
        </tr>
        <tr>
          <th>Answer</th>
          <td>{row.answer || "—"}</td>
        </tr>
        <tr>
          <th>Gold answer</th>
          <td>{row.gold_answer || "—"}</td>
        </tr>
        <tr>
          <th>Plan</th>
          <td>{row.plan || "—"}</td>
        </tr>
        <tr>
          <th>Plan check</th>
          <td>{planText(row)}</td>
        </tr>
        <tr>
          <th>Tools</th>
          <td>{toolsLine(row)}</td>
        </tr>
        <tr>
          <th>Tool calls</th>
          <td>{toolCallText(row)}</td>
        </tr>
        <tr>
          <th>Gold facts</th>
          <td>{factsLine(row.facts)}</td>
        </tr>
        <tr>
          <th>Accuracy</th>
          <td>{accuracyText(row.accuracy)}</td>
        </tr>
        <tr>
          <th>Judge</th>
          <td>
            G {scoreText(row.G)} · C {scoreText(row.C)} · R {scoreText(row.R)}
          </td>
        </tr>
        <tr>
          <th>Tokens</th>
          <td>{tokenText(row)}</td>
        </tr>
        <tr>
          <th>Time</th>
          <td>{timeText(row)}</td>
        </tr>
        <tr>
          <th>Trace</th>
          <td>
            {row.trace?.length ? (
              <pre>{JSON.stringify(row.trace, null, 2)}</pre>
            ) : (
              "—"
            )}
          </td>
        </tr>
      </tbody>
    </table>
  );
}

export default function EvalPage({ username, onBack, hidden = false, versions = "" }) {
  const [runs, setRuns] = useState(3);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("Idle");
  const [log, setLog] = useState([]);
  const [summary, setSummary] = useState([]);
  const [cases, setCases] = useState([]);
  const [casesNote, setCasesNote] = useState("Loading gold cases…");
  const [casesError, setCasesError] = useState(false);
  const [openId, setOpenId] = useState(null);
  const [openTip, setOpenTip] = useState(null);
  const [openRun, setOpenRun] = useState(null);

  useEffect(() => {
    let cancel = false;
    setLog([]);
    setSummary([]);
    setStatus("Idle");
    setOpenRun(null);
    setError("");
    (async () => {
      try {
        const res = await fetch("/api/eval/result", {
          headers: { Accept: "application/json", "X-Username": username },
        });
        const data = await res.json().catch(() => null);
        if (cancel || !res.ok || !data) return;
        if (Array.isArray(data.summary) && data.summary.length) setSummary(data.summary);
        if (Array.isArray(data.log) && data.log.length) setLog(data.log);
        if (data.status) setStatus(data.status);
        const times = Number(data.runs);
        if (Number.isInteger(times) && times >= 1 && times <= 5) setRuns(times);
      } catch {
        if (!cancel) setStatus("Idle");
      }
    })();
    return () => {
      cancel = true;
    };
  }, [username]);

  useEffect(() => {
    let cancel = false;
    (async () => {
      try {
        const res = await fetch("/api/eval/cases", {
          headers: { Accept: "application/json", "X-Username": username },
        });
        const data = await res.json().catch(() => null);
        if (!res.ok) {
          const detail = data?.detail || data?.message || `Could not load cases (${res.status})`;
          throw new Error(typeof detail === "string" ? detail : "Could not load cases");
        }
        if (cancel) return;
        setCases(Array.isArray(data) ? data : []);
        setCasesNote("");
        setCasesError(false);
      } catch (err) {
        if (!cancel) {
          setCasesNote(err.message || "Could not load cases");
          setCasesError(true);
        }
      }
    })();
    return () => {
      cancel = true;
    };
  }, [username]);

  useEffect(() => {
    if (!openId && !openTip && !openRun) return undefined;
    function onKey(ev) {
      if (ev.key !== "Escape") return;
      setOpenId(null);
      setOpenTip(null);
      setOpenRun(null);
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [openId, openTip, openRun]);

  async function start(e) {
    e.preventDefault();
    if (busy) return;
    const times = Number(runs);
    if (!Number.isInteger(times) || times < 1 || times > 5) {
      setError("Enter a whole number from 1 to 5.");
      return;
    }
    setBusy(true);
    setError("");
    setLog([]);
    setSummary([]);
    setOpenRun(null);
    setStatus("Starting");
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 60 * 60 * 1000);
    try {
      const res = await fetch("/api/eval/run", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "text/event-stream",
          "X-Username": username,
        },
        body: JSON.stringify({ runs: times }),
        signal: ctrl.signal,
      });
      if (!res.ok || !(res.headers.get("content-type") || "").includes("event-stream")) {
        const data = await res.json().catch(() => ({}));
        const detail = data.detail || data.message || `Eval did not start (${res.status})`;
        throw new Error(typeof detail === "string" ? detail : "Eval did not start");
      }
      const reader = res.body.getReader();
      const dec = new TextDecoder();
      let buf = "";
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        const chunks = buf.split("\n\n");
        buf = chunks.pop() || "";
        for (const block of chunks) {
          let event = "message";
          const dataLines = [];
          for (const line of block.split("\n")) {
            if (line.startsWith("event:")) event = line.slice(6).trim();
            else if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
          }
          if (!dataLines.length) continue;
          let data;
          try {
            data = JSON.parse(dataLines.join("\n"));
          } catch {
            continue;
          }
          if (data.summary) setSummary(data.summary);
          if (data.message) setStatus(data.message);
          if (event === "run") {
            setLog((prev) => [...prev, data]);
          }
          if (event === "error") {
            setError(data.message || "Eval stopped");
          }
        }
      }
    } catch (err) {
      setError(err?.name === "AbortError" ? "That took too long." : err.message || "Eval failed");
    } finally {
      clearTimeout(timer);
      setBusy(false);
    }
  }

  const rows = mergeRows(cases, summary);

  return (
    <div className="app" hidden={hidden}>
      <header className="banner">
        <div className="banner-inner">
          <div>
            <h1>Gold eval</h1>
            <p>Live G, C, and R, plus accuracy and tool calls.</p>
            {versions ? <p className="versions">{versions}</p> : null}
          </div>
          <div className="who">
            <span>{username}</span>
            <button className="ghost" type="button" onClick={onBack}>
              Deal chat
            </button>
          </div>
        </div>
      </header>
      <main>
      <section className="eval-panel">
        <p className="lede">
          Each start uploads {FILE_NAME} through the same ingest as chat, then runs
          Planless and With Plan. G, C, and R come from the live judge. Accuracy is a
          pass or a miss against the gold facts. Tool calls compares the run with the
          best-case count for each tool. Plan check is whether the turn skipped the checklist or
          called create_plan once before any work tool.
        </p>
        <form onSubmit={start} className="row">
          <label>
            Runs per case
            <input
              type="number"
              min={1}
              max={5}
              step={1}
              value={runs}
              disabled={busy}
              onChange={(ev) => setRuns(ev.target.value)}
            />
          </label>
          <button type="submit" disabled={busy}>
            {busy ? "Running…" : "Start"}
          </button>
          <span className="eval-status" aria-live="polite">
            {busy && <span className="spinner" aria-hidden="true" />}
            {status}
          </span>
        </form>
        {error && <p className="err">{error}</p>}
        {casesError && <p className="err">{casesNote}</p>}
        <table className="eval-table">
          <thead>
            <tr>
              <th>Case</th>
              <th>Scored</th>
              <th>G mean/Std</th>
              <th>C mean/Std</th>
              <th>R mean/Std</th>
              <th>Accuracy</th>
              <th className={openTip === "header-tools" ? "case-open" : undefined}>
                <ExpectTip
                  tipId="header-tools"
                  label="Tool calls"
                  open={openTip === "header-tools"}
                  onOpen={() => {
                    setOpenId(null);
                    setOpenTip("header-tools");
                  }}
                  onClose={() => setOpenTip(null)}
                  align="end"
                >
                  {cases.map((row) => (
                    <div key={row.id}>
                      <p className="tip-label">{row.id}</p>
                      <ExpectBody row={row} kind="tools" />
                    </div>
                  ))}
                </ExpectTip>
              </th>
              <th className={openTip === "header-plan" ? "case-open" : undefined}>
                <ExpectTip
                  tipId="header-plan"
                  label="Plan"
                  open={openTip === "header-plan"}
                  onOpen={() => {
                    setOpenId(null);
                    setOpenTip("header-plan");
                  }}
                  onClose={() => setOpenTip(null)}
                  align="end"
                >
                  {cases.map((row) => (
                    <div key={row.id}>
                      <p className="tip-label">{row.id}</p>
                      <ExpectBody row={row} kind="plan" />
                    </div>
                  ))}
                </ExpectTip>
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 ? (
              <tr>
                <td colSpan={8}>
                  {casesNote || "Means show up as runs finish."}
                </td>
              </tr>
            ) : (
              rows.map((row) => (
                <tr key={row.id}>
                  <CaseCell
                    row={row}
                    open={openId === row.id}
                    onOpen={(id) => {
                      setOpenTip(null);
                      setOpenId(id);
                    }}
                    onClose={() => setOpenId(null)}
                  />
                  <td>{row.G ? `${row.G.n}/${row.runs}` : "—"}</td>
                  <td>{meanStd(row.G)}</td>
                  <td>{meanStd(row.C)}</td>
                  <td>{meanStd(row.R)}</td>
                  <td>{ratio(row.accuracy_passed, row.runs)}</td>
                  <td className={openTip === `${row.id}:tools` ? "case-open" : undefined}>
                    <ExpectTip
                      tipId={`tools-${row.id}`}
                      label={ratio(row.tool_calls_passed, row.runs)}
                      open={openTip === `${row.id}:tools`}
                      onOpen={() => {
                        setOpenId(null);
                        setOpenTip(`${row.id}:tools`);
                      }}
                      onClose={() => setOpenTip(null)}
                    >
                      <ExpectBody row={row} kind="tools" />
                    </ExpectTip>
                  </td>
                  <td className={openTip === `${row.id}:plan` ? "case-open" : undefined}>
                    <ExpectTip
                      tipId={`plan-${row.id}`}
                      label={ratio(row.plan_passed, row.runs)}
                      open={openTip === `${row.id}:plan`}
                      onOpen={() => {
                        setOpenId(null);
                        setOpenTip(`${row.id}:plan`);
                      }}
                      onClose={() => setOpenTip(null)}
                      align="end"
                    >
                      <ExpectBody row={row} kind="plan" />
                    </ExpectTip>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
        <ol className="eval-log">
          {log.map((row, i) => {
            const key = `${row.case}-${row.run}-${i}`;
            const open = openRun === key;
            return (
              <li key={key}>
                <button
                  type="button"
                  className="run-name"
                  aria-expanded={open}
                  onClick={() => setOpenRun(open ? null : key)}
                >
                  <strong>
                    {row.case} · run {row.run} of {row.runs}
                  </strong>
                  {" · "}
                  G {scoreText(row.G)} · C {scoreText(row.C)} · R {scoreText(row.R)}
                  {" · "}
                  accuracy {accuracyText(row.accuracy)}
                  {" · "}
                  tool calls {toolCompare(row)}
                  {" · "}
                  plan {accuracyText(row.plan_ok)}
                  {" · "}
                  {timeText(row)}
                  {row.error ? ` · ${row.error}` : ""}
                </button>
                {open && <RunRecord row={row} />}
              </li>
            );
          })}
        </ol>
      </section>
      </main>
    </div>
  );
}
