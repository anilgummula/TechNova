"use client";
import { useState } from "react";
import { useRouter } from "next/navigation";
import { api, setToken } from "@/lib/api";

export default function Login() {
  const router = useRouter();
  const [mode, setMode] = useState("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e) {
    e.preventDefault();
    setError(""); setBusy(true);
    try {
      const r = await api(`/auth/${mode}`, { method: "POST", body: { email, password } });
      setToken(r.token);
      router.replace("/workspace");
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="center">
      <form className="card auth" onSubmit={submit}>
        <h1>TECHNOVA</h1>
        <p className="muted">{mode === "login" ? "Founder sign in" : "Create founder account"}</p>
        <input type="email" placeholder="Email" value={email} onChange={(e) => setEmail(e.target.value)} required />
        <input type="password" placeholder="Password (min 8)" value={password} onChange={(e) => setPassword(e.target.value)} minLength={8} required />
        {error && <div className="error">{error}</div>}
        <button disabled={busy}>{busy ? "..." : mode === "login" ? "Sign in" : "Register"}</button>
        <a className="link" onClick={() => setMode(mode === "login" ? "register" : "login")}>
          {mode === "login" ? "First time? Register" : "Have an account? Sign in"}
        </a>
      </form>
    </main>
  );
}
