"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { api, apiBase, clearToken, getToken } from "@/lib/api";

const AGENTS = ["Friday", "Jarvis", "Edith", "All"];

export default function Workspace() {
  const router = useRouter();
  const [view, setView] = useState("chat");
  const [projects, setProjects] = useState([]);
  const [agents, setAgents] = useState([]);
  const [active, setActive] = useState(null);
  const [error, setError] = useState("");

  const loadProjects = useCallback(async () => {
    const list = await api("/projects");
    setProjects(list);
    setActive((a) => list.find((p) => p.id === a?.id) || list[0] || null);
  }, []);

  useEffect(() => {
    if (!getToken()) return router.replace("/login");
    loadProjects().catch((e) => setError(e.message));
    api("/agents").then(setAgents).catch(() => {});
  }, [router, loadProjects]);

  const logout = () => { clearToken(); router.replace("/login"); };

  return (
    <div className="shell">
      <aside className="nav">
        <h2>TECHNOVA</h2>
        {[["chat", "Chat"], ["code", "Code"], ["projects", "Projects"], ["tasks", "Tasks"], ["github", "GitHub"], ["deploy", "Deployments"], ["approvals", "Approvals"], ["secrets", "Secrets"], ["infra", "Infrastructure"], ["logs", "Logs & Usage"], ["agents", "AI Teams"]].map(([k, l]) => (
          <button key={k} className={view === k ? "on" : ""} onClick={() => setView(k)}>{l}</button>
        ))}
        <div className="grow" />
        <button onClick={logout}>Sign out</button>
      </aside>

      <section className="main">
        {error && <div className="error">{error}</div>}
        {view === "projects" && (
          <Projects projects={projects} reload={loadProjects}
            select={(p) => { setActive(p); setView("chat"); }} />
        )}
        {view === "code" && <CodeWorkspace project={active} />}
        {view === "tasks" && <Tasks project={active} />}
        {view === "github" && <GitHubPanel project={active} />}
        {view === "deploy" && <Deployments project={active} />}
        {view === "approvals" && <Approvals />}
        {view === "secrets" && <Secrets project={active} />}
        {view === "infra" && <Infrastructure />}
        {view === "logs" && <LogsUsage />}
        {view === "agents" && <AgentsPanel agents={agents} setAgents={setAgents} />}
        {view === "chat" && (
          <Chat project={active} projects={projects} setActive={setActive} />
        )}
      </section>
    </div>
  );
}

function Projects({ projects, reload, select }) {
  const [name, setName] = useState("");
  const [repo, setRepo] = useState("");
  const [err, setErr] = useState("");

  async function create(e) {
    e.preventDefault(); setErr("");
    try {
      await api("/projects", { method: "POST", body: { name, repo_url: repo } });
      setName(""); setRepo(""); reload();
    } catch (x) { setErr(x.message); }
  }
  async function remove(p) {
    if (!confirm(`Delete "${p.name}" and its chat history?`)) return;
    await api(`/projects/${p.id}`, { method: "DELETE" }); reload();
  }

  return (
    <div className="pad">
      <h1>Projects</h1>
      <form className="row" onSubmit={create}>
        <input placeholder="Project name" value={name} onChange={(e) => setName(e.target.value)} required />
        <input placeholder="Repo URL (optional)" value={repo} onChange={(e) => setRepo(e.target.value)} />
        <button>Add</button>
      </form>
      {err && <div className="error">{err}</div>}
      <div className="grid">
        {projects.map((p) => (
          <div className="card" key={p.id}>
            <b>{p.name}</b>
            <span className="muted">{p.slug} · {p.status}</span>
            <span className="muted">Env: {p.environment} · Deploy: {p.deployment || "none"}</span>
            <div className="row">
              <button onClick={() => select(p)}>Open chat</button>
              <button className="danger" onClick={() => remove(p)}>Delete</button>
            </div>
          </div>
        ))}
        {!projects.length && <p className="muted">No projects yet.</p>}
      </div>
    </div>
  );
}

function AgentsPanel({ agents, setAgents }) {
  const [err, setErr] = useState("");
  async function change(key, patch) {
    setErr("");
    try {
      const a = await api(`/agents/${key}`, { method: "PATCH", body: patch });
      setAgents((list) => list.map((x) => (x.key === key ? a : x)));
    } catch (x) { setErr(x.message); }
  }
  return (
    <div className="pad">
      <h1>AI Teams</h1>
      <p className="muted">Pick a provider and type its model ID. Keys live in the backend .env.</p>
      {err && <div className="error">{err}</div>}
      <div className="grid">
        {agents.map((a) => (
          <div className="card" key={a.key}>
            <b>{a.name}</b>
            <span className="muted">{a.role}</span>
            <label className="muted">Provider
              <select value={a.provider} onChange={(e) => change(a.key, { provider: e.target.value })}>
                <option value="openai">OpenAI (GPT)</option>
                <option value="anthropic">Anthropic (Claude)</option>
                <option value="google">Google (Gemini)</option>
              </select>
            </label>
            <label className="muted">Model ID
              <input key={a.key + a.provider} defaultValue={a.model} placeholder="blank = provider default from .env"
                onBlur={(e) => e.target.value !== a.model && change(a.key, { model: e.target.value.trim() })} />
            </label>
          </div>
        ))}
      </div>
    </div>
  );
}

function MemoryPanel({ pid }) {
  const [notes, setNotes] = useState("");
  const [saved, setSaved] = useState(false);
  useEffect(() => { api(`/projects/${pid}/memory`).then((m) => setNotes(m.notes)).catch(() => {}); }, [pid]);
  async function save() {
    await api(`/projects/${pid}/memory`, { method: "PUT", body: { notes } });
    setSaved(true); setTimeout(() => setSaved(false), 1500);
  }
  return (
    <div className="card">
      <span className="muted">Project memory: facts, decisions and conventions every agent sees.</span>
      <textarea rows={5} value={notes} onChange={(e) => setNotes(e.target.value)} maxLength={8000}
        placeholder="e.g. Stack: Next.js + FastAPI. Never use localStorage for tokens." />
      <div className="row"><button onClick={save}>Save memory</button>{saved && <span className="muted">Saved</span>}</div>
    </div>
  );
}

function Chat({ project, projects, setActive }) {
  const [msgs, setMsgs] = useState([]);
  const [files, setFiles] = useState([]);
  const [text, setText] = useState("");
  const [err, setErr] = useState("");
  const [sending, setSending] = useState(false);
  const [showMem, setShowMem] = useState(false);
  const endRef = useRef(null);
  const pid = project?.id;

  const load = useCallback(async () => {
    if (!pid) return;
    setMsgs(await api(`/projects/${pid}/messages`));
    setFiles(await api(`/projects/${pid}/files`));
  }, [pid]);

  useEffect(() => { load().catch((e) => setErr(e.message)); }, [load]);
  useEffect(() => { endRef.current?.scrollIntoView({ behavior: "smooth" }); }, [msgs]);

  async function send(e) {
    e.preventDefault();
    if (!text.trim() || sending) return;
    setSending(true); setErr("");
    try {
      const added = await api(`/projects/${pid}/messages`, { method: "POST", body: { text } });
      setMsgs((m) => [...m, ...added]); setText("");
    } catch (x) { setErr(x.message); } finally { setSending(false); }
  }

  async function upload(e) {
    const f = e.target.files[0];
    if (!f) return;
    const form = new FormData();
    form.append("file", f);
    try {
      await api(`/projects/${pid}/files`, { method: "POST", form });
      setFiles(await api(`/projects/${pid}/files`));
    } catch (x) { setErr(x.message); }
    e.target.value = "";
  }

  if (!project) return <div className="pad"><h1>Chat</h1><p className="muted">Create a project first (Projects tab).</p></div>;

  return (
    <div className="chat">
      <header>
        <select value={pid} onChange={(e) => setActive(projects.find((p) => p.id === e.target.value))}>
          {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </select>
        <span className="muted">Files: {files.length}</span>
        <button type="button" onClick={() => setShowMem((v) => !v)}>Memory</button>
      </header>
      {showMem && <MemoryPanel pid={pid} />}
      <div className="log">
        {msgs.map((m) => (
          <div key={m.id} className={`msg ${m.author === "founder" ? "me" : ""}`}>
            <small>{m.author}</small>
            <div>{m.text}</div>
          </div>
        ))}
        {!msgs.length && <p className="muted">Tag @Friday, @Jarvis or @Edith to talk to one, or @All to ask all three. Use "/task goal" to run Friday → Jarvis → Edith (link a GitHub repo first to get a branch and pull request).</p>}
        {sending && <p className="muted">Agents are working… a full task can take a minute or two.</p>}
        <div ref={endRef} />
      </div>
      {err && <div className="error">{err}</div>}
      <form className="composer" onSubmit={send}>
        <label className="attach">＋<input type="file" hidden onChange={upload} /></label>
        <input value={text} onChange={(e) => setText(e.target.value)} placeholder="Message… or /task add a login page" />
        <button disabled={sending}>Send</button>
      </form>
      <div className="chips">
        {AGENTS.map((a) => <button type="button" key={a} onClick={() => setText((t) => `@${a} ${t}`)}>@{a}</button>)}
        <button type="button" onClick={() => setText((t) => `/task ${t}`)}>/task</button>
      </div>
    </div>
  );
}

function Tasks({ project }) {
  const [tasks, setTasks] = useState([]);
  const [runs, setRuns] = useState({});
  const [running, setRunning] = useState("");
  const [err, setErr] = useState("");
  const pid = project?.id;
  const load = useCallback(async () => {
    if (!pid) return;
    try {
      setTasks(await api(`/projects/${pid}/tasks`));
      const all = await api(`/projects/${pid}/runs`);
      const latest = {};
      for (const r of all) if (!latest[r.task_id]) latest[r.task_id] = r;  // newest first
      setRuns(latest);
    } catch (x) { setErr(x.message); }
  }, [pid]);
  useEffect(() => { load(); }, [load]);

  async function runTests(t) {
    setRunning(t.id); setErr("");
    try { await api(`/projects/${pid}/tasks/${t.id}/run-tests`, { method: "POST" }); await load(); }
    catch (x) { setErr(x.message); } finally { setRunning(""); }
  }

  async function merge(t) {
    if (!confirm(`Merge PR #${t.pr_number} into the default branch?`)) return;
    setErr("");
    try { await api(`/projects/${pid}/tasks/${t.id}/merge`, { method: "POST" }); load(); }
    catch (x) { setErr(x.message); }
  }

  if (!project) return <div className="pad"><h1>Tasks</h1><p className="muted">Create a project first.</p></div>;
  return (
    <div className="pad">
      <div className="row"><h1 style={{ flex: 1 }}>Tasks · {project.name}</h1><button onClick={load}>Refresh</button></div>
      {err && <div className="error">{err}</div>}
      <div className="grid">
        {tasks.map((t) => (
          <div className="card" key={t.id}>
            <b>{t.goal}</b>
            <span className="muted">Status: {t.status}{t.verdict ? ` · QA: ${t.verdict}` : ""}</span>
            <span className="muted">Criteria:</span>
            <ul style={{ margin: 0, paddingLeft: 18 }}>{t.criteria.map((c, i) => <li key={i}>{c}</li>)}</ul>
            {t.findings?.length > 0 && <>
              <span className="muted">Findings:</span>
              <ul style={{ margin: 0, paddingLeft: 18 }}>{t.findings.map((f, i) => <li key={i}>{f}</li>)}</ul>
            </>}
            <span className="muted">Hand-offs: {t.handoffs.map((h) => `${h.from}→${h.to}`).join(", ")}</span>
            {t.pr_url && <a className="link" href={t.pr_url} target="_blank" rel="noreferrer">PR #{t.pr_number} · {t.branch}</a>}
            {runs[t.id] && (
              <details>
                <summary className="muted">
                  Tests: {runs[t.id].status}{runs[t.id].stack ? ` · ${runs[t.id].stack}` : ""}
                  {runs[t.id].security?.length ? ` · ${runs[t.id].security.length} secret(s) flagged` : ""}
                </summary>
                {runs[t.id].security?.map((x, i) => <div key={i} className="error">{x.file}:{x.line} {x.kind}</div>)}
                {runs[t.id].error && <div className="error">{runs[t.id].error}</div>}
                <pre style={{ whiteSpace: "pre-wrap", maxHeight: 240, overflow: "auto", fontSize: 12 }}>{runs[t.id].log_tail}</pre>
              </details>
            )}
            {t.commit && <button disabled={running === t.id} onClick={() => runTests(t)}>{running === t.id ? "Running…" : "Run tests"}</button>}
            {t.verdict === "pass" && t.pr_number && t.status !== "merged" && (
              <button onClick={() => merge(t)}>Approve &amp; merge</button>
            )}
          </div>
        ))}
        {!tasks.length && <p className="muted">No tasks yet. In chat, send: /task your goal</p>}
      </div>
    </div>
  );
}

function GitHubPanel({ project }) {
  const [st, setSt] = useState(null);
  const [repo, setRepo] = useState(null);
  const [files, setFiles] = useState([]);
  const [name, setName] = useState("");
  const [link, setLink] = useState("");
  const [priv, setPriv] = useState(true);
  const [err, setErr] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const pid = project?.id;

  const load = useCallback(async () => {
    if (!pid) return;
    setErr("");
    try {
      const s = await api("/github/status");
      setSt(s);
      if (s.configured) setRepo(await api(`/projects/${pid}/repo`));
      setFiles(await api(`/projects/${pid}/files`));
    } catch (x) { setErr(x.message); }
  }, [pid]);
  useEffect(() => { load(); }, [load]);

  async function connect(mode) {
    setBusy(true); setErr("");
    try {
      await api(`/projects/${pid}/repo`, { method: "POST", body: { mode, name, repo: link, private: priv } });
      await load();
    } catch (x) { setErr(x.message); } finally { setBusy(false); }
  }
  async function importZip(f) {
    setBusy(true); setErr(""); setNote("");
    try {
      const r = await api(`/projects/${pid}/files/${f.id}/import`, { method: "POST" });
      setNote(`Imported ${r.files} files (skipped ${r.skipped}). PR: ${r.pr_url}`);
      await load();
    } catch (x) { setErr(x.message); } finally { setBusy(false); }
  }

  if (!project) return <div className="pad"><h1>GitHub</h1><p className="muted">Create a project first.</p></div>;
  return (
    <div className="pad">
      <div className="row"><h1 style={{ flex: 1 }}>GitHub · {project.name}</h1><button onClick={load}>Refresh</button></div>
      {err && <div className="error">{err}</div>}
      {st && !st.configured && <p className="muted">Add GITHUB_TOKEN to the backend .env and restart.</p>}
      {st?.configured && repo && !repo.linked && (
        <div className="grid">
          <div className="card">
            <b>Create new repo</b>
            <input placeholder={`Name (default: ${project.slug})`} value={name} onChange={(e) => setName(e.target.value)} />
            <label className="muted" style={{ flexDirection: "row", alignItems: "center" }}>
              <input type="checkbox" checked={priv} onChange={(e) => setPriv(e.target.checked)} style={{ width: "auto" }} /> Private
            </label>
            <button disabled={busy} onClick={() => connect("create")}>Create on {st.org || st.login}</button>
          </div>
          <div className="card">
            <b>Link existing repo</b>
            <input placeholder="owner/repo or URL" value={link} onChange={(e) => setLink(e.target.value)} />
            <button disabled={busy || !link} onClick={() => connect("link")}>Link</button>
          </div>
        </div>
      )}
      {repo?.linked && (
        <div className="grid">
          <div className="card">
            <a className="link" href={repo.url} target="_blank" rel="noreferrer">{repo.repo}</a>
            <span className="muted">Branches: {repo.branches.join(", ")}</span>
          </div>
          <div className="card">
            <b>Open pull requests</b>
            {repo.prs.map((p) => <a key={p.number} className="link" href={p.url} target="_blank" rel="noreferrer">#{p.number} {p.title}</a>)}
            {!repo.prs.length && <span className="muted">None</span>}
          </div>
          <div className="card">
            <b>Import uploaded ZIP</b>
            <span className="muted">Goes to a new branch + PR, never straight to main.</span>
            {files.filter((f) => f.name.toLowerCase().endsWith(".zip")).map((f) => (
              <button key={f.id} disabled={busy} onClick={() => importZip(f)}>{f.name}</button>
            ))}
            {!files.some((f) => f.name.toLowerCase().endsWith(".zip")) && <span className="muted">Upload a .zip in Chat (＋) first.</span>}
          </div>
        </div>
      )}
      {note && <p className="muted">{note}</p>}
    </div>
  );
}

const BUSY = ["queued", "building", "deploying"];
const short = (c) => (c ? c.slice(0, 7) : "");

function Deployments({ project }) {
  const [st, setSt] = useState(null);
  const [deps, setDeps] = useState([]);
  const [tasks, setTasks] = useState([]);
  const [taskId, setTaskId] = useState("");
  const [err, setErr] = useState("");
  const [note, setNote] = useState("");
  const pid = project?.id;

  const load = useCallback(async () => {
    if (!pid) return;
    try {
      setSt(await api("/deploy/status"));
      setDeps(await api(`/projects/${pid}/deployments`));
      setTasks((await api(`/projects/${pid}/tasks`)).filter((t) => t.verdict === "pass" && t.commit));
    } catch (x) { setErr(x.message); }
  }, [pid]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (!deps.some((d) => BUSY.includes(d.status))) return;
    const t = setInterval(load, 4000);
    return () => clearInterval(t);
  }, [deps, load]);

  async function act(path, label) {
    setErr(""); setNote("");
    try { await api(`/projects/${pid}/deployments${path}`, { method: "POST", body: path === "" ? { task_id: taskId || null } : undefined }); setNote(label); await load(); }
    catch (x) { setErr(x.message); }
  }

  if (!project) return <div className="pad"><h1>Deployments</h1><p className="muted">Create a project first.</p></div>;
  const live = (env) => deps.find((d) => d.env === env && d.status === "live");
  return (
    <div className="pad">
      <div className="row"><h1 style={{ flex: 1 }}>Deployments · {project.name}</h1><button onClick={load}>Refresh</button></div>
      {err && <div className="error">{err}</div>}
      {note && <p className="muted">{note}</p>}
      {st && !st.configured && <p className="muted">Add DEPLOYER_KEY to .env and restart to enable deployments.</p>}
      <div className="grid">
        {["staging", "production"].map((env) => (
          <div className="card" key={env}>
            <b>{env}</b>
            {live(env) ? (
              <>
                <a className="link" href={live(env).url} target="_blank" rel="noreferrer">{live(env).url}</a>
                <span className="muted">Commit {short(live(env).commit)} · live</span>
                <button className="danger" onClick={() => confirm(`Roll back ${env} to the previous release?`) && act(`/${live(env).id}/rollback`, "Rollback started")}>Rollback</button>
              </>
            ) : <span className="muted">Nothing live</span>}
          </div>
        ))}
        <div className="card">
          <b>Deploy to staging</b>
          <select value={taskId} onChange={(e) => setTaskId(e.target.value)}>
            <option value="">Default branch HEAD (no QA evidence)</option>
            {tasks.map((t) => <option key={t.id} value={t.id}>QA-passed: {t.goal.slice(0, 50)}</option>)}
          </select>
          <button onClick={() => act("", "Staging deployment started")} disabled={!st?.configured}>Deploy</button>
        </div>
      </div>
      <h3>History</h3>
      <div className="grid">
        {deps.map((d) => (
          <div className="card" key={d.id}>
            <b>{d.env} · {d.kind === "rollback" ? "rollback · " : ""}{d.status.replace("_", " ")}</b>
            <span className="muted">Commit {short(d.commit)}{d.rolled_back ? " · auto-rolled back" : ""}</span>
            {d.status === "live" && <a className="link" href={d.url} target="_blank" rel="noreferrer">{d.url}</a>}
            {BUSY.includes(d.status) && <span className="muted">Working… this page refreshes itself.</span>}
            {d.env === "staging" && d.status === "live" && <button onClick={() => act(`/${d.id}/promote`, "Production release is waiting in Approvals")}>Promote to production</button>}
            {d.log && <details><summary className="muted">Log</summary><pre style={{ whiteSpace: "pre-wrap", maxHeight: 200, overflow: "auto", fontSize: 12 }}>{d.log}</pre></details>}
          </div>
        ))}
        {!deps.length && <p className="muted">No deployments yet.</p>}
      </div>
    </div>
  );
}

function Approvals() {
  const [items, setItems] = useState([]);
  const [err, setErr] = useState("");
  const load = useCallback(async () => {
    try { setItems(await api("/approvals")); } catch (x) { setErr(x.message); }
  }, []);
  useEffect(() => { load(); }, [load]);

  async function decide(it, what) {
    setErr("");
    try { await api(`/projects/${it.project_id}/deployments/${it.id}/${what}`, { method: "POST" }); await load(); }
    catch (x) { setErr(x.message); }
  }
  return (
    <div className="pad">
      <div className="row"><h1 style={{ flex: 1 }}>Approvals</h1><button onClick={load}>Refresh</button></div>
      {err && <div className="error">{err}</div>}
      <div className="grid">
        {items.map((it) => (
          <div className="card" key={it.id}>
            <b>Production release · {it.project}</b>
            <span className="muted">Commit {short(it.commit)} → {it.host}</span>
            <span className="muted">Task: {it.task_goal || "none (no QA evidence)"}</span>
            <span className="muted">QA: {it.qa_verdict || "n/a"} · Tests: {it.test_status || "n/a"}</span>
            {it.staging_url && <a className="link" href={it.staging_url} target="_blank" rel="noreferrer">Check staging first: {it.staging_url}</a>}
            <div className="row">
              <button onClick={() => decide(it, "approve")}>Approve &amp; deploy</button>
              <button className="danger" onClick={() => decide(it, "reject")}>Reject</button>
            </div>
          </div>
        ))}
        {!items.length && <p className="muted">Nothing waiting for approval.</p>}
      </div>
    </div>
  );
}

const fmt = (n) => Number(n || 0).toLocaleString();
const when = (t) => (t ? new Date(t).toLocaleString() : "");

function Infrastructure() {
  const [d, setD] = useState(null);
  const [inc, setInc] = useState([]);
  const [err, setErr] = useState("");
  const load = useCallback(async () => {
    setErr("");
    try { setD(await api("/infra/status")); setInc(await api("/incidents")); } catch (x) { setErr(x.message); }
  }, []);
  useEffect(() => { load(); const t = setInterval(load, 30000); return () => clearInterval(t); }, [load]);
  const open = inc.filter((i) => i.status === "open");
  return (
    <div className="pad">
      <div className="row"><h1 style={{ flex: 1 }}>Infrastructure</h1><button onClick={load}>Refresh</button></div>
      {err && <div className="error">{err}</div>}
      {open.length > 0 && (
        <div className="card" style={{ borderColor: "var(--err)", marginBottom: 12 }}>
          <b className="error">Open incidents</b>
          {open.map((i) => <span key={i.id}>{i.project} · {i.env} · {i.detail} · since {when(i.opened_at)}</span>)}
        </div>
      )}
      {d && (
        <div className="grid">
          <div className="card">
            <b>Services</b>
            {d.services.map((s) => (
              <span key={s.name} className={s.ok ? "muted" : "error"}>{s.ok ? "●" : "○"} {s.name}: {s.detail}</span>
            ))}
          </div>
          <div className="card">
            <b>AI providers</b>
            {Object.entries(d.ai_keys).map(([k, v]) => <span key={k} className={v ? "muted" : "error"}>{v ? "●" : "○"} {k}: {v ? "key set" : "no key"}</span>)}
          </div>
          {d.host && (
            <div className="card">
              <b>Docker host</b>
              <span className="muted">Version {d.host.docker_version} · {d.host.containers_running} running</span>
              <span className="muted">{d.host.images} images · {fmt(d.host.images_mb)} MB</span>
              <span className="muted">Rollback needs old images: avoid docker image prune -a.</span>
            </div>
          )}
        </div>
      )}
      <h3>Running apps</h3>
      <div className="grid">
        {d?.apps.map((a) => (
          <div className="card" key={a.container}>
            <b>{a.slug} · {a.env}</b>
            <span className={a.healthy ? "muted" : "error"}>{a.healthy ? "healthy" : "unhealthy"} · {a.status} · {a.detail}</span>
            <span className="muted">{a.image}</span>
          </div>
        ))}
        {d && !d.apps.length && <p className="muted">No apps deployed.</p>}
      </div>
      {inc.length > 0 && <>
        <h3>Incident history</h3>
        {inc.map((i) => <div key={i.id} className="muted">{i.status} · {i.project} {i.env} · {when(i.opened_at)}{i.resolved_at ? ` → ${when(i.resolved_at)}` : ""}</div>)}
      </>}
    </div>
  );
}

function LogsUsage() {
  const [tab, setTab] = useState("usage");
  const [days, setDays] = useState(30);
  const [u, setU] = useState(null);
  const [audit, setAudit] = useState([]);
  const [err, setErr] = useState("");
  useEffect(() => {
    setErr("");
    (tab === "usage" ? api(`/usage?days=${days}`).then(setU) : api("/audit?limit=100").then(setAudit)).catch((x) => setErr(x.message));
  }, [tab, days]);
  const max = Math.max(1, ...(u?.by_day.map((d) => d.tokens) || [1]));
  return (
    <div className="pad">
      <div className="row">
        <h1 style={{ flex: 1 }}>Logs &amp; Usage</h1>
        <button onClick={() => setTab("usage")} className={tab === "usage" ? "" : "danger"}>Usage</button>
        <button onClick={() => setTab("audit")} className={tab === "audit" ? "" : "danger"}>Audit log</button>
      </div>
      {err && <div className="error">{err}</div>}
      {tab === "usage" && u && (
        <>
          <div className="row">
            <select value={days} onChange={(e) => setDays(Number(e.target.value))}>
              {[7, 30, 90].map((n) => <option key={n} value={n}>Last {n} days</option>)}
            </select>
            <span className="muted">
              {fmt(u.total.calls)} calls · {fmt(u.total.input)} in / {fmt(u.total.output)} out tokens ·
              today {fmt(u.today_tokens)}{u.daily_cap ? ` of ${fmt(u.daily_cap)} cap` : " (no daily cap)"}
            </span>
          </div>
          <div className="card" style={{ marginTop: 12 }}>
            <b>Tokens per day</b>
            <div style={{ display: "flex", gap: 3, alignItems: "flex-end", height: 90 }}>
              {u.by_day.map((d) => <div key={d.day} title={`${d.day}: ${fmt(d.tokens)}`} style={{ flex: 1, minWidth: 4, background: "var(--accent)", height: `${Math.max(3, (d.tokens / max) * 100)}%` }} />)}
            </div>
          </div>
          <div className="grid">
            {u.by_agent.map((a, i) => (
              <div className="card" key={i}>
                <b>{a.agent}</b>
                <span className="muted">{a.provider} · {a.model}</span>
                <span className="muted">{fmt(a.calls)} calls · {fmt(a.input)} in / {fmt(a.output)} out</span>
              </div>
            ))}
            {!u.by_agent.length && <p className="muted">No AI usage in this period.</p>}
          </div>
        </>
      )}
      {tab === "audit" && (
        <div style={{ marginTop: 12 }}>
          {audit.map((a, i) => (
            <div key={i} className="muted" style={{ padding: "4px 0", borderBottom: "1px solid var(--line)" }}>
              {when(a.at)} · <b>{a.action}</b> {a.target && `· ${a.target.slice(-8)}`} {Object.keys(a.detail || {}).length ? `· ${JSON.stringify(a.detail).slice(0, 120)}` : ""}
            </div>
          ))}
          {!audit.length && <p className="muted">No entries yet.</p>}
        </div>
      )}
    </div>
  );
}

function Secrets({ project }) {
  const [rows, setRows] = useState([]);
  const [env, setEnv] = useState("staging");
  const [name, setName] = useState("");
  const [value, setValue] = useState("");
  const [err, setErr] = useState("");
  const [note, setNote] = useState("");
  const pid = project?.id;
  const load = useCallback(async () => {
    if (!pid) return;
    try { setRows(await api(`/projects/${pid}/secrets`)); } catch (x) { setErr(x.message); }
  }, [pid]);
  useEffect(() => { load(); }, [load]);

  async function save(e) {
    e.preventDefault(); setErr(""); setNote("");
    try {
      await api(`/projects/${pid}/secrets`, { method: "PUT", body: { env, name: name.trim().toUpperCase(), value } });
      setName(""); setValue(""); setNote("Saved. Redeploy this environment for the app to pick it up."); await load();
    } catch (x) { setErr(x.message); }
  }
  async function remove(r) {
    if (!confirm(`Delete ${r.name} from ${r.env}?`)) return;
    try { await api(`/projects/${pid}/secrets/${r.env}/${r.name}`, { method: "DELETE" }); await load(); }
    catch (x) { setErr(x.message); }
  }

  if (!project) return <div className="pad"><h1>Secrets</h1><p className="muted">Create a project first.</p></div>;
  return (
    <div className="pad">
      <h1>Secrets · {project.name}</h1>
      <p className="muted">Encrypted environment variables for deployed apps. Values are write-only: they can be replaced or deleted, never read back, and AI agents never see them.</p>
      {err && <div className="error">{err}</div>}
      {note && <p className="muted">{note}</p>}
      <form className="row" onSubmit={save}>
        <select value={env} onChange={(e) => setEnv(e.target.value)}>
          <option value="staging">staging</option>
          <option value="production">production</option>
        </select>
        <input placeholder="NAME (e.g. DATABASE_URL)" value={name} onChange={(e) => setName(e.target.value)} required />
        <input type="password" placeholder="Value" autoComplete="new-password" value={value} onChange={(e) => setValue(e.target.value)} required />
        <button>Save</button>
      </form>
      <div className="grid">
        {rows.map((r) => (
          <div className="card" key={r.env + r.name}>
            <b>{r.name}</b>
            <span className="muted">{r.env} · set {new Date(r.updated_at).toLocaleString()} · value hidden</span>
            <button className="danger" onClick={() => remove(r)}>Delete</button>
          </div>
        ))}
        {!rows.length && <p className="muted">No secrets yet.</p>}
      </div>
    </div>
  );
}

function CodeWorkspace({ project }) {
  const [info, setInfo] = useState(null);
  const [path, setPath] = useState("");
  const [text, setText] = useState("");
  const [orig, setOrig] = useState("");
  const [err, setErr] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const pid = project?.id;
  const dirty = path && text !== orig;

  const load = useCallback(async () => {
    if (!pid) return;
    try { setInfo(await api(`/projects/${pid}/code`)); } catch (x) { setErr(x.message); }
  }, [pid]);
  useEffect(() => { setPath(""); setText(""); setOrig(""); load(); }, [pid, load]);

  async function open(p) {
    if (dirty && !confirm("Discard unsaved changes to the open file?")) return;
    setErr(""); setNote("");
    try {
      const f = await api(`/projects/${pid}/code/file?path=${encodeURIComponent(p)}`);
      setPath(f.path); setText(f.content); setOrig(f.content);
    } catch (x) { setErr(x.message); }
  }
  async function save() {
    setErr(""); setNote("");
    try { await api(`/projects/${pid}/code/file`, { method: "PUT", body: { path, content: text } }); setOrig(text); setNote("Saved"); await load(); }
    catch (x) { setErr(x.message); }
  }
  async function newFile() {
    const p = prompt("New file path (folders allowed, e.g. src/app.js):");
    if (!p) return;
    setErr(""); setNote("");
    try { await api(`/projects/${pid}/code/file`, { method: "PUT", body: { path: p.trim(), content: "" } }); await load(); await open(p.trim()); }
    catch (x) { setErr(x.message); }
  }
  async function remove() {
    if (!confirm(`Delete ${path}?`)) return;
    setErr(""); setNote("");
    try { await api(`/projects/${pid}/code/file?path=${encodeURIComponent(path)}`, { method: "DELETE" }); setPath(""); setText(""); setOrig(""); await load(); }
    catch (x) { setErr(x.message); }
  }
  async function pull() {
    if (!confirm("Replace the whole workspace with the GitHub version? Unpushed edits are lost.")) return;
    setBusy(true); setErr(""); setNote("");
    try { const r = await api(`/projects/${pid}/code/pull`, { method: "POST" }); setNote(`Pulled ${r.files} files from ${r.commit} (skipped ${r.skipped}).`); setPath(""); setText(""); setOrig(""); await load(); }
    catch (x) { setErr(x.message); } finally { setBusy(false); }
  }
  async function push() {
    if (dirty && !confirm("You have unsaved changes in the open file. Push without them?")) return;
    setBusy(true); setErr(""); setNote("");
    try { const r = await api(`/projects/${pid}/code/push`, { method: "POST", body: { message: "" } }); setNote(`Pull request opened: ${r.pr_url}`); await load(); }
    catch (x) { setErr(x.message); } finally { setBusy(false); }
  }
  async function download() {
    setErr("");
    try {
      const res = await fetch(`${apiBase()}/api/projects/${pid}/code/zip`, { headers: { Authorization: `Bearer ${getToken()}` } });
      if (!res.ok) throw new Error("Download failed");
      const url = URL.createObjectURL(await res.blob());
      const a = document.createElement("a"); a.href = url; a.download = `${project.slug}.zip`; a.click(); URL.revokeObjectURL(url);
    } catch (x) { setErr(x.message); }
  }

  if (!project) return <div className="pad"><h1>Code</h1><p className="muted">Create a project first.</p></div>;
  const files = info?.files || [];
  return (
    <div className="pad">
      <div className="row">
        <h1 style={{ flex: 1 }}>Code · {project.name}</h1>
        <button onClick={newFile}>New file</button>
        <button onClick={download} disabled={!files.length}>Download zip</button>
        <button onClick={pull} disabled={busy || !info?.repo}>Pull from GitHub</button>
        <button onClick={push} disabled={busy || !info?.repo || !files.length}>Push to GitHub (PR)</button>
      </div>
      <p className="muted">
        {info?.repo ? `Repo: ${info.repo}. Push never writes to main: it opens a pull request.` : "No GitHub repo linked yet (GitHub tab). You can still build and edit here, then link one and push."}
        {info?.pending_deletes ? ` ${info.pending_deletes} deletion(s) will be pushed.` : ""}
        {info?.last_push_url && <> Last PR: <a className="link" href={info.last_push_url} target="_blank" rel="noreferrer">{info.last_push_url}</a></>}
      </p>
      {err && <div className="error">{err}</div>}
      {note && <p className="muted">{note}</p>}
      <div className="code">
        <div className="card">
          <b>Files ({files.length})</b>
          {files.map((f) => (
            <a key={f.path} className="link" style={{ textAlign: "left", fontWeight: f.path === path ? 700 : 400 }} onClick={() => open(f.path)}>
              {f.path} <span className="muted">· {f.size}b · {f.updated_by}</span>
            </a>
          ))}
          {!files.length && <span className="muted">Empty. Run /task in Chat and Jarvis will put his files here, or create one yourself.</span>}
        </div>
        <div className="card">
          {path ? (
            <>
              <div className="row"><b style={{ flex: 1 }}>{path}{dirty ? " ●" : ""}</b>
                <button onClick={save} disabled={!dirty}>Save</button>
                <button className="danger" onClick={remove}>Delete</button></div>
              <textarea className="editor" spellCheck={false} value={text} onChange={(e) => setText(e.target.value)}
                onKeyDown={(e) => { if ((e.ctrlKey || e.metaKey) && e.key === "s") { e.preventDefault(); if (dirty) save(); } }} />
            </>
          ) : <span className="muted">Select a file to view or edit it.</span>}
        </div>
      </div>
    </div>
  );
}
