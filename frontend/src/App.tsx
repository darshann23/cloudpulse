import React, { useEffect, useState, useCallback, useRef } from "react";
import { api, clearTokens, formatIST, getToken, setTokens } from "./api";

type Tab = "overview" | "monitors" | "incidents" | "logs" | "chaos" | "status" | "settings";

function statusBadge(st: string) {
  if (st === "UP" || st === "OPERATIONAL" || st === "RESOLVED" || st === "INFO") return "badge b-up";
  if (st === "DEGRADED" || st === "DEGRADED_PERFORMANCE" || st === "WARN") return "badge b-degraded";
  if (st === "DOWN" || st === "MAJOR_OUTAGE" || st === "OPEN" || st === "ERROR") return "badge b-down";
  return "badge b-info";
}

function LatencyChart({ points }: { points: any[] }) {
  if (!points.length) return <p className="muted small">Waiting for probe check telemetry…</p>;
  const W = 540, H = 180, padL = 44, padR = 14, padT = 16, padB = 26;
  const maxL = Math.max(...points.map((p) => p.total_ms || 0), 100) * 1.15;
  const pw = W - padL - padR, ph = H - padT - padB;
  const xOf = (i: number) => padL + (i / Math.max(1, points.length - 1)) * pw;
  const yOf = (ms: number) => padT + ph - (ms / maxL) * ph;
  const path = points.map((p, i) => `${i === 0 ? "M" : "L"}${xOf(i).toFixed(1)},${yOf(p.total_ms).toFixed(1)}`).join(" ");
  return (
    <svg viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", height: "auto", display: "block", background: "#0e1624", borderRadius: 10, border: "1px solid #253650" }}>
      {[0, 0.5, 1].map((f) => {
        const y = padT + ph * (1 - f);
        return (
          <g key={f}>
            <line x1={padL} y1={y} x2={padL + pw} y2={y} stroke="#1f2e45" strokeWidth="1" />
            <text x={padL - 6} y={y + 3} textAnchor="end" fill="#8298b3" fontSize="9">{Math.round(maxL * f)}</text>
          </g>
        );
      })}
      <path d={path} fill="none" stroke="#3b82f6" strokeWidth="2.2" />
      {points.map((p, i) => (
        <circle
          key={p.id || i}
          cx={xOf(i)}
          cy={yOf(p.total_ms)}
          r={p.is_anomaly || !p.ok ? 4.2 : 2.6}
          fill={!p.ok ? "#ef4444" : p.is_anomaly ? "#f59e0b" : "#10b981"}
        />
      ))}
      <text x={padL + pw / 2} y={H - 7} textAnchor="middle" fill="#8298b3" fontSize="9">
        Green = Healthy · Amber = Latency Anomaly (Z-Score) · Red = Failure
      </text>
    </svg>
  );
}

export default function App() {
  const [auth, setAuth] = useState<any>(null);
  const [checkingAuth, setCheckingAuth] = useState(true);
  const [authMode, setAuthMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("admin@cloudpulse.in");
  const [password, setPassword] = useState("CloudPulse@2026");
  const [orgName, setOrgName] = useState("");
  const [fullName, setFullName] = useState("");
  const [authErr, setAuthErr] = useState("");

  const [tab, setTab] = useState<Tab>("overview");
  const [wsLive, setWsLive] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const [err, setErr] = useState("");

  const [overview, setOverview] = useState<any>(null);
  const [monitors, setMonitors] = useState<any[]>([]);
  const [selectedMonitor, setSelectedMonitor] = useState<number | null>(null);
  const [checks, setChecks] = useState<any[]>([]);
  const [incidents, setIncidents] = useState<any[]>([]);
  const [logs, setLogs] = useState<any[]>([]);
  const [logLevel, setLogLevel] = useState("");
  const [logQ, setLogQ] = useState("");
  const [apiKeys, setApiKeys] = useState<any[]>([]);
  const [newKeyVal, setNewKeyVal] = useState<string | null>(null);
  const [channels, setChannels] = useState<any[]>([]);
  const [pubStatus, setPubStatus] = useState<any>(null);
  const [chaosState, setChaosState] = useState<any>({ upi: "healthy", ondc: "healthy", tracking: "healthy" });

  // New monitor form
  const [mName, setMName] = useState("");
  const [mUrl, setMUrl] = useState("");
  const [mTag, setMTag] = useState("api");
  const [mInterval, setMInterval] = useState(15);

  // Settings forms
  const [kName, setKName] = useState("");
  const [chName, setChName] = useState("");
  const [chUrl, setChUrl] = useState("");

  const wsRef = useRef<WebSocket | null>(null);

  const showToast = (msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(null), 4500);
  };

  const refreshAll = useCallback(async () => {
    if (!getToken()) return;
    try {
      const [ov, ms, inc] = await Promise.all([
        api("/api/v1/overview"),
        api("/api/v1/monitors"),
        api("/api/v1/incidents"),
      ]);
      setOverview(ov);
      setMonitors(ms.monitors || []);
      setIncidents(inc.incidents || []);
      const firstId = selectedMonitor ?? ms.monitors?.[0]?.id ?? null;
      if (firstId) {
        setSelectedMonitor(firstId);
        const ck = await api(`/api/v1/monitors/${firstId}/checks?limit=35`);
        setChecks(ck.checks || []);
      }
    } catch (e: any) {
      setErr(e.message);
    }
  }, [selectedMonitor]);

  const loadLogs = useCallback(async () => {
    const qs = new URLSearchParams();
    if (logLevel) qs.set("level", logLevel);
    if (logQ) qs.set("q", logQ);
    const res = await api(`/api/v1/logs?${qs.toString()}`);
    setLogs(res.logs || []);
  }, [logLevel, logQ]);

  const loadSettings = useCallback(async () => {
    const [k, c] = await Promise.all([api("/api/v1/api-keys"), api("/api/v1/alert-channels")]);
    setApiKeys(k.api_keys || []);
    setChannels(c.channels || []);
  }, []);

  const loadStatusPage = useCallback(async () => {
    const slug = auth?.org?.slug || "india-fintech";
    const data = await fetch(`/api/v1/status/${slug}`).then((r) => r.json());
    setPubStatus(data);
  }, [auth]);

  const loadChaos = useCallback(async () => {
    try {
      const r = await fetch("/demo-ctrl/control");
      if (r.ok) {
        const d = await r.json();
        setChaosState(d.services);
      }
    } catch {}
  }, []);

  useEffect(() => {
    const token = getToken();
    if (!token) {
      setCheckingAuth(false);
      return;
    }
    api("/api/v1/auth/me")
      .then((d) => setAuth(d))
      .catch(() => clearTokens())
      .finally(() => setCheckingAuth(false));
  }, []);

  useEffect(() => {
    if (!auth) return;
    refreshAll();
    loadLogs();
    loadSettings();
    loadStatusPage();
    loadChaos();

    const timer = setInterval(refreshAll, 8000);
    // Live WebSocket subscription
    const proto = window.location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${window.location.host}/ws/live?token=${encodeURIComponent(getToken() || "")}`);
    wsRef.current = ws;
    ws.onopen = () => setWsLive(true);
    ws.onclose = () => setWsLive(false);
    ws.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data);
        if (msg.type === "probe_update") {
          refreshAll();
          if (msg.incident_event?.type === "incident_opened") {
            showToast(`🚨 INCIDENT OPENED: ${msg.incident_event.title}`);
          } else if (msg.incident_event?.type === "incident_resolved") {
            showToast(`✅ RECOVERED (MTTR ${msg.incident_event.mttr_sec}s): ${msg.name}`);
          } else if (msg.is_anomaly) {
            showToast(`⚠️ Latency Anomaly: ${msg.name} (${msg.latency_ms} ms, z=${msg.zscore})`);
          }
        }
      } catch {}
    };
    return () => {
      clearInterval(timer);
      ws.close();
    };
  }, [auth]);

  async function handleAuth(e: React.FormEvent) {
    e.preventDefault();
    setAuthErr("");
    try {
      const path = authMode === "login" ? "/api/v1/auth/login" : "/api/v1/auth/register";
      const body = authMode === "login"
        ? { email, password }
        : { org_name: orgName, full_name: fullName, email, password, region: "ap-south-1" };
      const res = await api(path, { method: "POST", body: JSON.stringify(body) });
      setTokens(res.access_token, res.refresh_token);
      setAuth({ user: res.user, org: res.org, broker_mode: "live" });
    } catch (e: any) {
      setAuthErr(e.message);
    }
  }

  async function createMonitor(e: React.FormEvent) {
    e.preventDefault();
    setErr("");
    try {
      await api("/api/v1/monitors", {
        method: "POST",
        body: JSON.stringify({ name: mName, url: mUrl, service_tag: mTag, interval_sec: Number(mInterval), region: "ap-south-1" }),
      });
      setMName("");
      setMUrl("");
      showToast("Monitor created & queued in scheduler.");
      refreshAll();
    } catch (e: any) {
      setErr(e.message);
    }
  }

  async function setDemoMode(service: string, mode: string) {
    try {
      const r = await fetch("/demo-ctrl/control", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ service, mode }),
      });
      const d = await r.json();
      setChaosState(d.services);
      showToast(`Demo service '${service}' set to ${mode.toUpperCase()} — watch probes react!`);
    } catch {
      setErr("Demo target microservice (port 8090) is not reachable.");
    }
  }

  async function sendDemoLog() {
    try {
      await api("/api/v1/logs", {
        method: "POST",
        headers: { "X-API-Key": "cp_live_demo_india_ap_south_1_key" },
        body: JSON.stringify({
          logs: [{ service: "upi-payments", level: "INFO", message: "Manual test log ingested via API Key + Token-Bucket limiter (ap-south-1)." }],
        }),
      });
      showToast("Test log accepted (HTTP 202)!");
      loadLogs();
    } catch (e: any) {
      setErr(e.message);
    }
  }

  if (checkingAuth) return <div className="auth-wrap"><p className="muted">Loading CloudPulse…</p></div>;

  if (!auth) {
    return (
      <div className="auth-wrap">
        <div className="auth-card">
          <div className="brand-row">
            <span className="pulse-dot" />
            <div>
              <h1>CloudPulse</h1>
              <p className="muted small" style={{ margin: 0 }}>India Cloud-Native Edition · AWS ap-south-1 (Mumbai)</p>
            </div>
          </div>
          {authErr && <div className="error-banner">{authErr}</div>}
          <form onSubmit={handleAuth}>
            {authMode === "register" && (
              <>
                <label className="label">Organization Name</label>
                <input className="input" value={orgName} onChange={(e) => setOrgName(e.target.value)} required placeholder="Acme India Cloud" />
                <label className="label">Full Name</label>
                <input className="input" value={fullName} onChange={(e) => setFullName(e.target.value)} required placeholder="Your Name" />
              </>
            )}
            <label className="label">Email</label>
            <input className="input" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
            <label className="label">Password</label>
            <input className="input" type="password" value={password} onChange={(e) => setPassword(e.target.value)} required />
            <button className="btn btn-primary full" type="submit">
              {authMode === "login" ? "Sign In to Workspace" : "Create Multi-Tenant Workspace"}
            </button>
          </form>
          <p className="muted small" style={{ marginTop: 14, textAlign: "center" }}>
            {authMode === "login" ? (
              <>New org? <button className="btn btn-outline btn-sm" onClick={() => setAuthMode("register")}>Register</button></>
            ) : (
              <>Have an account? <button className="btn btn-outline btn-sm" onClick={() => setAuthMode("login")}>Sign In</button></>
            )}
          </p>
          <div className="panel" style={{ marginTop: 12, padding: 10, fontSize: "0.78rem" }}>
            <strong>Demo Login (Pre-Seeded):</strong> <code>admin@cloudpulse.in</code> / <code>CloudPulse@2026</code>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand-row" style={{ marginBottom: 4 }}>
          <span className={`pulse-dot ${wsLive ? "" : "off"}`} />
          <div>
            <h2 style={{ fontSize: "1.05rem", margin: 0 }}>CloudPulse</h2>
            <span className="muted small">ap-south-1 · IST</span>
          </div>
        </div>
        <nav className="nav">
          {([
            ["overview", "Overview & SLA"],
            ["monitors", "Monitors & SSRF Guard"],
            ["incidents", `Incidents (${overview?.open_incidents ?? 0})`],
            ["logs", "Log Explorer"],
            ["chaos", "Viva Chaos Control"],
            ["status", "Public Status Page"],
            ["settings", "API Keys & Alerts"],
          ] as [Tab, string][]).map(([id, label]) => (
            <button
              key={id}
              className={`nav-btn ${tab === id ? "active" : ""}`}
              onClick={() => {
                setTab(id);
                if (id === "logs") loadLogs();
                if (id === "settings") loadSettings();
                if (id === "status") loadStatusPage();
                if (id === "chaos") loadChaos();
              }}
            >
              {label}
            </button>
          ))}
        </nav>
        <div className="sidebar-foot">
          <div><strong>{auth.org?.name}</strong></div>
          <div>{auth.user?.email} ({auth.user?.role})</div>
          <div style={{ marginTop: 6 }}>Broker: <code>{overview?.broker_mode || "in-memory"}</code></div>
          <button className="btn btn-outline btn-sm full" style={{ marginTop: 10 }} onClick={() => { clearTokens(); setAuth(null); }}>
            Sign Out
          </button>
        </div>
      </aside>

      <div className="main">
        <header className="topbar">
          <div>
            <h1 style={{ fontSize: "1.18rem", margin: 0 }}>
              {tab === "overview" && "Distributed Observability Overview"}
              {tab === "monitors" && "Monitors, TLS Checks & SSRF Defense"}
              {tab === "incidents" && "Incident Timeline & MTTR"}
              {tab === "logs" && "Structured Log Ingestion & Explorer"}
              {tab === "chaos" && "Live Viva Demo — Fault Injection Control"}
              {tab === "status" && `Public Status Page (/status/${auth.org?.slug})`}
              {tab === "settings" && "API Keys & Alert Delivery Channels"}
            </h1>
            <span className="muted small">WebSocket: {wsLive ? "Connected (Live Push)" : "Reconnecting…"} · Region: AWS Mumbai (ap-south-1)</span>
          </div>
          <div className="row">
            <a className="btn btn-outline btn-sm" href="/metrics" target="_blank" rel="noreferrer" style={{ textDecoration: "none" }}>Prometheus /metrics</a>
            <button className="btn btn-outline btn-sm" onClick={refreshAll}>Refresh</button>
          </div>
        </header>

        <main className="content">
          {err && <div className="error-banner">{err} <button className="btn btn-sm btn-outline" style={{ marginLeft: 8 }} onClick={() => setErr("")}>Dismiss</button></div>}

          {tab === "overview" && (
            <>
              <div className="kpi-grid">
                <div className="kpi">
                  <div className="kpi-label">Overall SLA Uptime</div>
                  <div className="kpi-val">{overview?.sla?.uptime_pct ?? 100}%</div>
                  <div className="kpi-sub">{overview?.sla?.total ?? 0} recent checks</div>
                </div>
                <div className="kpi">
                  <div className="kpi-label">Services Healthy</div>
                  <div className="kpi-val">{overview?.up_count ?? 0} / {overview?.total_monitors ?? 0}</div>
                  <div className="kpi-sub">Degraded: {overview?.degraded_count ?? 0} · Down: {overview?.down_count ?? 0}</div>
                </div>
                <div className="kpi">
                  <div className="kpi-label">Open Incidents</div>
                  <div className="kpi-val" style={{ color: (overview?.open_incidents ?? 0) > 0 ? "#fca5a5" : "#6ee7b7" }}>
                    {overview?.open_incidents ?? 0}
                  </div>
                  <div className="kpi-sub">Anomalies flagged: {overview?.anomalies_detected ?? 0}</div>
                </div>
                <div className="kpi">
                  <div className="kpi-label">P95 Latency / Avg MTTR</div>
                  <div className="kpi-val">{overview?.sla?.p95_ms ?? "—"} <small style={{ fontSize: "0.9rem" }}>ms</small></div>
                  <div className="kpi-sub">MTTR: {overview?.avg_mttr_sec != null ? `${overview.avg_mttr_sec}s` : "No resolved yet"}</div>
                </div>
              </div>

              <div className="grid-2">
                <div className="panel">
                  <div className="panel-head">
                    <h3>Latency Telemetry (ms)</h3>
                    <select
                      className="input"
                      style={{ width: 220, margin: 0 }}
                      value={selectedMonitor || ""}
                      onChange={async (e) => {
                        const id = Number(e.target.value);
                        setSelectedMonitor(id);
                        const ck = await api(`/api/v1/monitors/${id}/checks?limit=35`);
                        setChecks(ck.checks || []);
                      }}
                    >
                      {monitors.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
                    </select>
                  </div>
                  <LatencyChart points={checks} />
                </div>

                <div className="panel">
                  <h3>Live Monitors</h3>
                  <table>
                    <thead><tr><th>Service</th><th>Status</th><th>Latency</th><th></th></tr></thead>
                    <tbody>
                      {monitors.map((m) => (
                        <tr key={m.id}>
                          <td><strong>{m.name}</strong><div className="muted small">{m.region}</div></td>
                          <td><span className={statusBadge(m.status)}>{m.status}</span></td>
                          <td>{m.last_latency_ms != null ? `${Math.round(m.last_latency_ms)} ms` : "—"}</td>
                          <td>
                            <button className="btn btn-outline btn-sm" onClick={async () => { await api(`/api/v1/monitors/${m.id}/check`, { method: "POST" }); refreshAll(); }}>
                              Probe
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </>
          )}

          {tab === "monitors" && (
            <div className="grid-2">
              <div className="panel">
                <h3>Add Monitor (Protected by SSRF Defense)</h3>
                <p className="muted small">Try submitting <code>http://169.254.169.254/latest/meta-data/</code> to demonstrate live cloud metadata SSRF blocking!</p>
                <form onSubmit={createMonitor}>
                  <label className="label">Monitor Name</label>
                  <input className="input" value={mName} onChange={(e) => setMName(e.target.value)} required placeholder="e.g., Public API Health" />
                  <label className="label">Target URL (http/https)</label>
                  <input className="input" value={mUrl} onChange={(e) => setMUrl(e.target.value)} required placeholder="https://example.com" />
                  <div className="grid-2">
                    <div><label className="label">Service Tag</label><input className="input" value={mTag} onChange={(e) => setMTag(e.target.value)} /></div>
                    <div><label className="label">Interval (sec)</label><input className="input" type="number" min={5} value={mInterval} onChange={(e) => setMInterval(Number(e.target.value))} /></div>
                  </div>
                  <button className="btn btn-primary full" type="submit">Create Monitor</button>
                </form>
              </div>
              <div className="panel table-scroll">
                <h3>Active Monitors</h3>
                <table>
                  <thead><tr><th>Name / URL</th><th>Status</th><th>Interval</th><th>SSL</th></tr></thead>
                  <tbody>
                    {monitors.map((m) => (
                      <tr key={m.id}>
                        <td><strong>{m.name}</strong><div className="muted small">{m.url}</div></td>
                        <td><span className={statusBadge(m.status)}>{m.status}</span></td>
                        <td>{m.interval_sec}s</td>
                        <td>{m.ssl_days_remaining != null ? `${m.ssl_days_remaining}d` : "HTTP"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {tab === "incidents" && (
            <div className="panel table-scroll">
              <h3>Incident State Machine &amp; Post-Mortems</h3>
              <table>
                <thead><tr><th>ID</th><th>Title &amp; Cause</th><th>State</th><th>Started (IST)</th><th>MTTR</th><th>Action</th></tr></thead>
                <tbody>
                  {!incidents.length && <tr><td colSpan={6} className="muted">No incidents recorded yet. Use <strong>Viva Chaos Control</strong> to crash a service and watch an incident appear live!</td></tr>}
                  {incidents.map((i) => (
                    <tr key={i.id}>
                      <td>#{i.id}</td>
                      <td><strong>{i.title}</strong><div className="muted small">{i.cause}</div></td>
                      <td><span className={statusBadge(i.state)}>{i.state}</span></td>
                      <td>{formatIST(i.started_at)}</td>
                      <td>{i.mttr_sec != null ? `${i.mttr_sec}s` : "Active"}</td>
                      <td>
                        {i.state === "OPEN" && (
                          <button className="btn btn-accent btn-sm" onClick={async () => { await api(`/api/v1/incidents/${i.id}`, { method: "PATCH", body: JSON.stringify({ state: "RESOLVED" }) }); refreshAll(); }}>
                            Resolve
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {tab === "logs" && (
            <div className="panel">
              <div className="panel-head">
                <div className="row">
                  <select className="input" style={{ width: 130, margin: 0 }} value={logLevel} onChange={(e) => setLogLevel(e.target.value)}>
                    <option value="">All Levels</option>
                    <option value="INFO">INFO</option>
                    <option value="WARN">WARN</option>
                    <option value="ERROR">ERROR</option>
                  </select>
                  <input className="input" style={{ width: 220, margin: 0 }} placeholder="Search logs…" value={logQ} onChange={(e) => setLogQ(e.target.value)} />
                  <button className="btn btn-outline btn-sm" onClick={loadLogs}>Filter</button>
                </div>
                <button className="btn btn-accent btn-sm" onClick={sendDemoLog}>Ingest Test Log (API Key)</button>
              </div>
              <div className="table-scroll">
                <table>
                  <thead><tr><th>Timestamp (IST)</th><th>Service</th><th>Level</th><th>Message</th></tr></thead>
                  <tbody>
                    {logs.map((l) => (
                      <tr key={l.id}>
                        <td className="small muted">{formatIST(l.timestamp)}</td>
                        <td><code>{l.service}</code></td>
                        <td><span className={statusBadge(l.level)}>{l.level}</span></td>
                        <td>{l.message}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {tab === "chaos" && (
            <div className="panel">
              <h3>Live Fault Injection (College Viva &amp; Interview Showcase)</h3>
              <p className="muted small">Toggle any India demo microservice below to <strong>Slow Spike (~650 ms)</strong> or <strong>Down (HTTP 503)</strong>. Within 10–25 seconds, CloudPulse’s async workers catch it, open an incident, send a live WebSocket alert, and compute MTTR when restored!</p>
              <div className="grid-3" style={{ marginTop: 12 }}>
                {[
                  ["upi", "UPI Payment Gateway"],
                  ["ondc", "ONDC Order Routing API"],
                  ["tracking", "Shipment Tracking Service"],
                ].map(([svc, label]) => (
                  <div key={svc} className="panel" style={{ background: "var(--surface-2)" }}>
                    <h3>{label}</h3>
                    <div style={{ margin: "6px 0 12px" }}>
                      Current: <span className={statusBadge(chaosState[svc] === "healthy" ? "UP" : chaosState[svc] === "slow" ? "DEGRADED" : "DOWN")}>
                        {(chaosState[svc] || "healthy").toUpperCase()}
                      </span>
                    </div>
                    <div className="row">
                      <button className="btn btn-accent btn-sm" onClick={() => setDemoMode(svc, "healthy")}>Healthy</button>
                      <button className="btn btn-warn btn-sm" onClick={() => setDemoMode(svc, "slow")}>Slow Spike</button>
                      <button className="btn btn-danger btn-sm" onClick={() => setDemoMode(svc, "down")}>Crash (503)</button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {tab === "status" && pubStatus && (
            <div className="panel">
              <div className="panel-head">
                <div>
                  <h2>{pubStatus.org_name}</h2>
                  <span className="muted small">Public Status Endpoint: <code>GET /api/v1/status/{pubStatus.slug}</code></span>
                </div>
                <span className={statusBadge(pubStatus.overall_status)}>{pubStatus.overall_status.replace(/_/g, " ")}</span>
              </div>
              {pubStatus.services?.map((s: any) => (
                <div key={s.id} className="panel" style={{ background: "var(--surface-2)", marginBottom: 10 }}>
                  <div className="panel-head" style={{ marginBottom: 6 }}>
                    <strong>{s.name} <span className="muted small">({s.region})</span></strong>
                    <div className="row">
                      <span className="small muted">{s.uptime_pct}% uptime</span>
                      <span className={statusBadge(s.status)}>{s.status}</span>
                    </div>
                  </div>
                  <div className="bars">
                    {s.history_bars.map((ok: boolean, i: number) => <div key={i} className={`bar ${ok ? "" : "fail"}`} />)}
                  </div>
                </div>
              ))}
            </div>
          )}

          {tab === "settings" && (
            <div className="grid-2">
              <div className="panel">
                <h3>API Keys (SHA-256 Hashed)</h3>
                {newKeyVal && <div className="panel" style={{ background: "rgba(16,185,129,0.12)", borderColor: "#10b981", marginBottom: 10 }}><strong>Copy Now (Shown Once):</strong><br /><code>{newKeyVal}</code></div>}
                <form className="row" onSubmit={async (e) => {
                  e.preventDefault();
                  const r = await api("/api/v1/api-keys", { method: "POST", body: JSON.stringify({ name: kName }) });
                  setNewKeyVal(r.raw_key);
                  setKName("");
                  loadSettings();
                }}>
                  <input className="input" style={{ flex: 1, margin: 0 }} placeholder="Key name (e.g. prod-logger)" value={kName} onChange={(e) => setKName(e.target.value)} required />
                  <button className="btn btn-primary btn-sm" type="submit">Generate</button>
                </form>
                <table style={{ marginTop: 10 }}>
                  <thead><tr><th>Name</th><th>Prefix</th><th>Last Used</th></tr></thead>
                  <tbody>{apiKeys.map((k) => <tr key={k.id}><td>{k.name}</td><td><code>{k.prefix}…</code></td><td className="small muted">{formatIST(k.last_used_at)}</td></tr>)}</tbody>
                </table>
              </div>
              <div className="panel">
                <h3>Alert Channels (Webhook SSRF-Protected)</h3>
                <form onSubmit={async (e) => {
                  e.preventDefault();
                  try {
                    await api("/api/v1/alert-channels", { method: "POST", body: JSON.stringify({ name: chName, kind: "webhook", target_url: chUrl }) });
                    setChName(""); setChUrl(""); loadSettings(); showToast("Webhook channel saved!");
                  } catch (ex: any) { setErr(ex.message); }
                }}>
                  <input className="input" placeholder="Channel name (e.g. Slack #ops)" value={chName} onChange={(e) => setChName(e.target.value)} required />
                  <input className="input" placeholder="https://hooks.slack.com/..." value={chUrl} onChange={(e) => setChUrl(e.target.value)} required />
                  <button className="btn btn-primary btn-sm" type="submit">Add Webhook</button>
                </form>
                <table style={{ marginTop: 10 }}>
                  <thead><tr><th>Name</th><th>Type</th></tr></thead>
                  <tbody>{channels.map((c) => <tr key={c.id}><td>{c.name}</td><td><code>{c.kind}</code></td></tr>)}</tbody>
                </table>
              </div>
            </div>
          )}
        </main>
      </div>

      {toast && <div className="toast">{toast}</div>}
    </div>
  );
}
