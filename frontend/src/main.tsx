import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "./style.css";

const API = import.meta.env.VITE_API_URL || "http://localhost:8000";
type Run = {
  id: string;
  state: string;
  connected: boolean;
  packets: number;
  wake_confidence: number;
  provider: string;
  provider_status?: string;
  logs: { timestamp: string; message: string }[];
};
type Session = {
  id: string;
  started_at: string;
  ended_at?: string;
  signal_quality: number;
  channel_quality: number[];
  latency_ms: number | null;
  model_version: string;
  intents: { timestamp: string; intent: string; confidence: number }[];
  results: { action: string; response: string }[];
};
type Status = { simulation: Run; session: Session | null };
const percent = (value?: number) =>
  value === undefined ? "—" : Math.round(value * 100) + "%";
const message = (e: unknown) => (e instanceof Error ? e.message : String(e));

async function api(path: string, body?: unknown) {
  let token = sessionStorage.getItem("nivo");
  if (!token) {
    const login = await fetch(API + "/api/v1/auth/demo", { method: "POST" });
    if (!login.ok) throw Error("Demo access unavailable");
    token = (await login.json()).access_token as string;
    sessionStorage.setItem("nivo", token);
  }
  const response = await fetch(API + "/api/v1/" + path, {
    method: body === undefined ? "GET" : "POST",
    headers: {
      Authorization: "Bearer " + token,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body),
  });
  if (response.status === 401) {
    sessionStorage.removeItem("nivo");
    sessionStorage.removeItem("username");
    window.location.reload();
  }
  const result = await response.json();
  if (!response.ok)
    throw Error(
      typeof result.detail === "string"
        ? result.detail
        : "Request failed. Check input format.",
    );
  return result;
}

function App() {
  const [account, setAccount] = useState(sessionStorage.getItem("username"));
  async function authenticate(mode: string, form: HTMLFormElement) {
    setBusy(true);
    setError("");
    try {
      const credentials = Object.fromEntries(new FormData(form));
      if (mode === "logout") {
        if (sessionStorage.getItem("nivo")) await api("auth/logout", {});
        sessionStorage.removeItem("nivo");
        sessionStorage.removeItem("username");
        setAccount(null);
      } else {
        const response = await fetch(API + "/api/v1/auth/" + mode, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(credentials),
        });
        if (!response.ok)
          throw Error("Check your credentials or choose a different username.");
        sessionStorage.setItem("nivo", (await response.json()).access_token);
        sessionStorage.setItem("username", String(credentials.username));
        setAccount(String(credentials.username));
      }
      form.reset();
      setTraining("");
      setStatus(undefined);
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  const [status, setStatus] = useState<Status>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("simulation");
  const [training, setTraining] = useState("");
  const run = status?.simulation,
    s = status?.session;
  const running = run && !["ERROR", "COMPLETE", "STOPPED"].includes(run.state);
  async function command(stop = false) {
    setBusy(true);
    setError("");
    try {
      if (stop && run) await api("simulations/" + run.id + "/stop", {});
      else
        setStatus(
          await api("simulations/start", {
            task: query,
            application: "dashboard",
          }),
        );
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  async function calibrate(file: File) {
    setBusy(true);
    setError("");
    setTraining("");
    try {
      const trials = JSON.parse(await file.text());
      if (!Array.isArray(trials))
        throw Error("Expected an array of labeled trials");
      const { calibration_id } = await api("calibration/start", {
        trials: trials.length,
      });
      for (const trial of trials)
        await api("calibration/" + calibration_id + "/trials", trial);
      const result = await api("calibration/complete", { calibration_id });
      setTraining(
        "Model " +
          result.model_version.slice(0, 8) +
          " ready · " +
          result.evaluated +
          " trials evaluated · " +
          percent(result.accuracy ?? undefined) +
          " accuracy",
      );
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    if (!running || !run) return;
    let cancelled = false,
      timer = 0;
    async function poll() {
      try {
        const next = await api("simulations/" + run?.id);
        if (!cancelled) {
          setStatus(next);
          setError("");
        }
      } catch (e) {
        if (!cancelled) setError(message(e));
      }
      if (!cancelled) timer = window.setTimeout(poll, 400);
    }
    timer = window.setTimeout(poll, 400);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [run?.id, running]);
  const last = s?.intents[s.intents.length - 1];
  const seconds = s
    ? Math.max(
        0,
        ((s.ended_at ? Date.parse(s.ended_at) : Date.now()) -
          Date.parse(s.started_at)) /
          1000,
      )
    : 0;
  return (
    <main>
      <header>
        <span className="orb">N</span>
        <div>
          <h1>NIVO</h1>
          <p>BioSignal interaction console</p>
        </div>
        <button
          className={running ? "stop" : ""}
          disabled={busy}
          onClick={() => command(!!running)}
        >
          {running ? "Stop simulator" : "Start simulator"}
        </button>
      </header>
      <details>
        <summary>
          {account || "Demo access · Sign in to keep calibration across visits"}
        </summary>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const button = (e.nativeEvent as SubmitEvent)
              .submitter as HTMLButtonElement;
            authenticate(button?.value || "login", e.currentTarget);
          }}
        >
          <fieldset disabled={busy || running}>
            {account ? (
              <button value="logout">Sign out</button>
            ) : (
              <>
                <input
                  name="username"
                  placeholder="Username"
                  autoComplete="username"
                  required
                  minLength={3}
                />
                <input
                  name="password"
                  type="password"
                  placeholder="Password · 12+ characters"
                  autoComplete="current-password"
                  required
                  minLength={12}
                />
                <button value="login">Sign in</button>{" "}
                <button value="register">Register</button>
              </>
            )}
          </fieldset>
        </form>
      </details>
      <section className="hero">
        <div>
          <label>ASSISTANT STATUS</label>
          <h2>{run?.state || "SLEEPING"}</h2>
          <p>Local wake detection · 250 Hz · 6 channels</p>
          <p>
            {s
              ? "Session " +
                s.id.slice(0, 13) +
                " · model " +
                s.model_version.slice(0, 10)
              : "A NIVO cue opens the session."}
          </p>
        </div>
        <div className="pulse" />
      </section>
      <label>
        README search or AI prompt{" "}
        <input
          value={query}
          disabled={busy || running}
          onChange={(e) => setQuery(e.target.value)}
        />
      </label>
      {error && <p role="alert">{error}</p>}
      <div className="grid">
        <Card t="WebSocket" v={run?.connected ? "Connected" : "Disconnected"} />
        <Card t="Wake confidence" v={percent(run?.wake_confidence)} />
        <Card t="Session duration" v={seconds.toFixed(1) + " s"} />
        <Card t="Packets" v={String(run?.packets ?? 0)} />
        <Card
          t="Last intent"
          v={last ? last.intent + " · " + percent(last.confidence) : "—"}
        />
        <Card
          t="Processing latency"
          v={s?.latency_ms != null ? s.latency_ms + " ms" : "—"}
        />
        <Card t="Signal quality" v={percent(s?.signal_quality)} />
        <Card
          t="Channel quality"
          v={["Fp1", "Fp2", "C3", "C4", "O1", "O2"]
            .map((c, i) => c + " " + percent(s?.channel_quality[i]))
            .join(" · ")}
        />
        <Card
          t="AI provider"
          v={
            (run?.provider || "—") +
            (s?.results.some((r) => r.action === "error")
              ? " · unavailable"
              : run?.provider_status
                ? " · " + run.provider_status
                : "")
          }
        />
      </div>
      <section className="intent-notes">
        <label>ACTIONS &amp; AI RESPONSES</label>
        <div>
          {s?.intents.map((event, i) => (
            <article key={event.timestamp}>
              <strong>
                {event.intent} · {percent(event.confidence)}
              </strong>
              <span>
                {s.results[i]?.action} ·{" "}
                {new Date(event.timestamp).toLocaleTimeString()}
              </span>
              <p>{s.results[i]?.response}</p>
            </article>
          ))}
        </div>
        {!last && <p>Waiting for an accepted intent.</p>}
      </section>
      <section className="logs">
        <label>STREAM LOG</label>
        <pre>
          {run?.logs
            .map((l) => "[" + l.timestamp + "] " + l.message)
            .join("\n") || "Ready."}
        </pre>
      </section>
      <section className="intent-notes">
        <label>
          CALIBRATION · Upload labeled JSON trials to train{" "}
          <input
            type="file"
            accept=".json"
            disabled={busy || running}
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) calibrate(file);
              e.target.value = "";
            }}
          />
        </label>
        <p>
          {training ||
            "Include NIVO and REST trials, each with six channels of 250 samples. Files are saved on the API host."}
        </p>
      </section>
    </main>
  );
}
function Card({ t, v }: { t: string; v: string }) {
  return (
    <article>
      <label>{t}</label>
      <strong>{v}</strong>
    </article>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
