export const BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export const getToken = () =>
  typeof window === "undefined" ? null : localStorage.getItem("tn_token");
export const setToken = (t) => localStorage.setItem("tn_token", t);
export const clearToken = () => localStorage.removeItem("tn_token");

export async function api(path, { method = "GET", body, form } = {}) {
  const headers = {};
  const t = getToken();
  if (t) headers.Authorization = `Bearer ${t}`;
  if (body) headers["Content-Type"] = "application/json";
  const res = await fetch(`${BASE}/api${path}`, {
    method, headers, body: form || (body ? JSON.stringify(body) : undefined),
  });
  if (res.status === 401 && typeof window !== "undefined" && !path.startsWith("/auth/")) {
    clearToken();
    window.location.href = "/login";
    throw new Error("Session expired");
  }
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const j = await res.json();
      msg = typeof j.detail === "string" ? j.detail : "Invalid input";
    } catch {}
    throw new Error(msg);
  }
  return res.status === 204 ? null : res.json();
}
