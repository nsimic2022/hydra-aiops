// Talking to the portal (same origin, cookies of the Authelia session). Never throws.

export const DEMO = new URLSearchParams(location.search).has("demo");

export async function getJSON(url) {
  try {
    const r = await fetch(url, { cache: "no-store", credentials: "same-origin" });
    const d = await r.json().catch(() => ({ error: `HTTP ${r.status}` }));
    if (!r.ok && !d.error) d.error = `HTTP ${r.status}`;
    return d;
  } catch (err) {
    return { error: "the portal does not answer" };
  }
}

/** POST JSON → { ok, msg, ...answer } */
export async function postJSON(url, body) {
  try {
    const r = await fetch(url, { method: "POST", credentials: "same-origin", cache: "no-store",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
    const d = await r.json().catch(() => ({}));
    return { ...d, ok: r.ok && d.ok !== false, msg: d.msg || d.error || (r.ok ? "" : `HTTP ${r.status}`) };
  } catch (err) {
    return { ok: false, msg: "the portal does not answer" };
  }
}

/** Actions with side effects: in demo mode nothing is sent */
export async function act(url, body) {
  if (DEMO) return { ok: true, msg: "Demo: nothing is sent." };
  return postJSON(url, body);
}

export async function copyText(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(text); return true; }
  } catch (err) { /* fall back below */ }
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.className = "copy-tmp";
  document.body.append(ta);
  ta.select();
  let ok = false;
  try { ok = document.execCommand("copy"); } catch (err) { ok = false; }
  ta.remove();
  return ok;
}

/** localStorage that never throws (private mode) */
export const store = {
  get(k, dflt = "") { try { return localStorage.getItem(k) ?? dflt; } catch (_) { return dflt; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch (_) { /* private mode */ } },
};
