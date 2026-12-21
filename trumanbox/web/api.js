// Client for the TrumanBox HTTP API (docs/ARCHITECTURE.md, "HTTP surface").
// Secrets never travel in URLs: they go in JSON bodies and come back in JSON.

export const NAME_RE = /^[a-z][a-z0-9-]{0,23}$/;

export class ApiError extends Error {
  constructor(status, message, body) {
    super(message || `HTTP ${status}`);
    this.name = "ApiError";
    this.status = status; // 0 means the daemon did not answer
    this.body = body;
  }
}

async function request(method, path, body, { raw = false, signal } = {}) {
  const init = {
    method,
    credentials: "same-origin",
    cache: "no-store",
    headers: { Accept: raw ? "image/png" : "application/json" },
    signal,
  };
  if (body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(path, init);
  } catch (err) {
    if (err && err.name === "AbortError") throw err;
    throw new ApiError(0, "network");
  }
  if (raw && res.ok) return res.blob();
  let data = null;
  const text = await res.text();
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = null;
    }
  }
  if (!res.ok) {
    const message = data && (data.error || data.message || data.detail);
    throw new ApiError(res.status, typeof message === "string" ? message : "", data);
  }
  return data ?? {};
}

const enc = encodeURIComponent;

/** Epoch seconds (what the daemon sends) to milliseconds. */
function toMillis(seconds) {
  return typeof seconds === "number" && seconds > 0 ? seconds * 1000 : null;
}

// The shapes below are the contract in docs/ARCHITECTURE.md ("HTTP surface"). Fields the daemon may not
// send yet (memory_mb, autonomy, idle_sleep_minutes, status.asleep) are optional: absent means "unknown".

/** A session used within this window counts as "working now". */
export const WORKING_MS = 15000;

/** An agent session that is in a call right now, or made one a moment ago. */
export function isWorking(session) {
  return session.busy || (Boolean(session.lastUsed) && Date.now() - session.lastUsed < WORKING_MS);
}

function num(value) {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null;
}

function normSession(s) {
  return {
    id: String(s.id),
    client: String(s.client || "agent") + (s.lane ? ` · ${s.lane}` : ""),
    windows: Number(s.windows) || 0,
    lastUsed: toMillis(s.last_used),
    busy: s.busy === true,
    hasFocus: s.has_focus === true,
  };
}

function normFocus(f) {
  if (!f) return null;
  const kind = f.kind === "person" ? "person" : "agent";
  const reason = String(f.reason || "");
  return {
    who: String(f.who || ""),
    kind,
    reason,
    session: f.session ? String(f.session) : "",
    until: toMillis(f.until),
    // An agent that called box_view holds the screen for a person who has not arrived yet.
    needsPerson: kind === "agent" && (f.needs_person === true || /\bperson\b/i.test(reason)),
  };
}

function normBox(raw) {
  const st = raw.status || {};
  const status = { display: st.display === true, browser: st.browser === true, rdp: st.rdp === true };
  let health = "degraded";
  if (st.stopped) health = "stopped";
  else if (st.asleep) health = "asleep";
  else if (st.up && status.rdp) health = "running";
  else if (!status.display && !status.browser) health = "starting";
  return {
    name: String(raw.name),
    purpose: String(raw.purpose || ""),
    index: Number(raw.index) || 0,
    rdpPort: Number(raw.rdp_port) || 0,
    status,
    health,
    memoryMb: num(raw.memory_mb),
    freedMb: st.asleep ? num(raw.freed_mb) : null, // what going to sleep gave back
    fresh: st.asleep === true && st.fresh === true, // created, never started: its browser waits for the first use
    autonomy: raw.autonomy === "full" || raw.autonomy === "ask" ? raw.autonomy : null,
    idleSleepMinutes: num(raw.idle_sleep_minutes), // effective value: the box's own or the installation's
    idleSleepDefault: raw.idle_sleep_default === true,
    showPointer: raw.show_pointer !== false,
    pace: raw.pace === "fast" || raw.pace === "natural" ? raw.pace : null, // null: a TrumanBox without pacing
    imageQuality: ["low", "normal", "high"].includes(raw.image_quality) ? raw.image_quality : null, // screenshots for agents
    tokens: raw.tokens && typeof raw.tokens === "object" ? { total: num(raw.tokens.tokens) || 0, calls: num(raw.tokens.calls) || 0, top: (raw.tokens.top || []).map((x) => String(x.tool)) } : null,
    sessions: (raw.sessions || []).map(normSession),
    focus: normFocus(raw.focus),
    // Box memory: what the person wrote and what TrumanBox learned (absent on an older daemon).
    notes: typeof raw.notes === "string" ? raw.notes : null,
    sites: Array.isArray(raw.sites) ? raw.sites.map(String) : null,
    siteNotes: raw.site_notes && typeof raw.site_notes === "object" && !Array.isArray(raw.site_notes) ? { ...raw.site_notes } : null,
    seenSites: (raw.seen_sites || []).map((s) => String(s.site)),
    alerts: (raw.alerts || []).map(normAlert), // sensitive actions, newest first
    logins: (raw.logins || []).map((l) => ({ site: String(l.site), state: String(l.state), expires: l.expires || null, why: String(l.why || ""), seen: l.seen === true })),
    // Chrome profiles in the box's browser and the one agents use (absent on an older daemon).
    chromeProfile: raw.chrome_profile && typeof raw.chrome_profile === "object" ? normProfile(raw.chrome_profile) : null,
    chromeProfiles: (raw.chrome_profiles || []).map(normProfile),
    chromeSync: typeof raw.chrome_sync === "boolean" ? raw.chrome_sync : null,
  };
}

function normProfile(p) {
  return { dir: String(p.dir || ""), name: String(p.name || p.dir || ""), account: String(p.account || ""), sync: p.sync === true };
}

/** What a profile is called in the panel: its account if it has one, else its name. */
export function profileLabel(p) {
  return p ? p.account || p.name : "";
}

/** Memory of the whole container: `{usedMb, limitMb, percent, pressurePercent}`, or null on an older daemon. */
function normMemory(raw) {
  if (!raw || num(raw.used_mb) === null || num(raw.limit_mb) === null) return null;
  return { usedMb: num(raw.used_mb), limitMb: num(raw.limit_mb), percent: num(raw.percent) ?? 0, pressurePercent: num(raw.pressure_percent) ?? 0 };
}

/** The first-run checklist: `{viewer, agent, task, dismissed}`, or null on a daemon that does not send it. */
function normOnboarding(raw) {
  if (!raw || typeof raw !== "object") return null;
  return { viewer: raw.viewer === true, agent: raw.agent === true, task: raw.task === true, dismissed: raw.dismissed === true };
}

function normState(raw) {
  const boxes = (raw.boxes || []).map(normBox).sort((a, b) => a.index - b.index);
  const known = boxes.filter((b) => b.memoryMb !== null);
  return {
    version: String(raw.version || ""),
    setupDone: raw.setup_done === true,
    authenticated: raw.authenticated === true,
    minAdminPassword: Number(raw.min_admin_password) || 8,
    maxBoxes: Number(raw.max_boxes) || 10,
    idleSleepMinutes: num(raw.idle_sleep_minutes), // the installation's default
    memoryMb: num(raw.memory_mb) ?? (known.length ? known.reduce((sum, b) => sum + b.memoryMb, 0) : null),
    containerMemory: normMemory(raw.memory),
    peopleUrl: typeof raw.people_url === "string" ? raw.people_url : "", // the address shown to people
    passwordGenerated: raw.password_generated === true, // an installer made it up; the person has not chosen yet
    onboarding: normOnboarding(raw.onboarding),
    secretRequests: (raw.secret_requests || []).map(normRequest), // agents asking the person for a secret
    handoffs: (raw.handoffs || []).map(normHandoff), // agents asking the person for an approval, a code or a turn
    vault: normVaultStatus(raw.vault), // null on a daemon without box secrets
    locale: raw.locale === "en" || raw.locale === "es" ? raw.locale : "auto", // settings.json "locale"
    updateCheck: raw.update_check !== false, // settings.json "update_check": the panel's daily look at GitHub
    boxes,
  };
}

/** A sensitive action (a secret filled, a form sent after it): names and sites, never a value. */
/** A handoff request (trumanbox/handoff.py): what an agent asks the person for, from box_view {ask}. */
export function normHandoff(r) {
  return {
    id: String(r.id || ""),
    box: String(r.box || ""),
    kind: ["approve", "code", "takeover"].includes(r.kind) ? r.kind : "takeover",
    text: String(r.text || ""),
    site: String(r.site || ""),
    status: String(r.status || "pending"),
    note: String(r.note || ""),
    who: String(r.who || ""),
    purpose: String(r.purpose || ""),
    at: toMillis(r.at),
    answeredAt: toMillis(r.answered_at),
  };
}

export function normAlert(e) {
  return { at: toMillis(e.at), kind: e.kind === "submit_after_fill" ? "submit_after_fill" : "secret_filled", secret: String(e.secret || ""), origin: String(e.origin || ""), who: String(e.who || ""), field: String(e.field || "") };
}

/** The vault passphrase: `{passphrase, locked, autoLockMinutes, locksAt}`, or null when not sent. */
function normVaultStatus(raw) {
  if (!raw || typeof raw !== "object") return null;
  return { passphrase: raw.passphrase === true, locked: raw.locked === true, autoLockMinutes: Number(raw.auto_lock_minutes) || 0, locksAt: toMillis(raw.locks_at) };
}

/** One request of box_request_secret: what the agent asked to be stored. Never a value. */
function normRequest(r) {
  return { box: String(r.box || ""), name: String(r.name || ""), site: String(r.site || ""), note: String(r.note || ""), created: Number(r.created) || 0 };
}

/** Only string values: `commands` is rendered key by key. */
function normCommands(raw) {
  const out = {};
  for (const [key, value] of Object.entries(raw || {})) {
    if (typeof value === "string" && value) out[key] = value;
  }
  return out;
}

/** GET /api/boxes/<box>/secrets, and each entry of `boxes` in the answers of setup and create. */
function normSecrets(raw) {
  const rdp = raw.rdp || {};
  return {
    name: String(raw.box ?? raw.name ?? ""),
    password: String(raw.password || rdp.password || ""),
    rdpAddress: String(rdp.address || (rdp.host && rdp.port ? `${rdp.host}:${rdp.port}` : "")),
    rdpUser: String(rdp.username || ""),
    viewerUrl: String(raw.viewer_url || ""),
    mcpUrl: String(raw.mcp_url || ""),
    agentToken: String(raw.agent_token || ""),
    commands: normCommands(raw.commands),
  };
}

export const api = {
  /** One handoff request, for its page (/h/<id>). Panel session only. */
  async handoff(id) {
    return normHandoff(await request("GET", `/api/handoff/${enc(id)}`));
  },
  /** action: approve | deny | done. */
  async answerHandoff(id, action, note = "") {
    return normHandoff(await request("POST", `/api/handoff/${enc(id)}`, { action, note }));
  },
  /** Types a one-time code into the box's focused field; the code is never sent back. */
  async handoffCode(id, code, enter = false) {
    return normHandoff(await request("POST", `/api/handoff/${enc(id)}/code`, { code, enter }));
  },
  /** Never throws on 401: returns {authed:false, setupDone} so the caller can route. */
  async boot() {
    try {
      const state = normState(await request("GET", "/api/state"));
      return { authed: state.setupDone && state.authenticated, state };
    } catch (err) {
      if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
        return { authed: false, state: normState({ ...err.body, setup_done: err.body?.setup_done !== false }) };
      }
      throw err;
    }
  },
  async state(signal) {
    return normState(await request("GET", "/api/state", undefined, { signal }));
  },
  /** Returns the connection details of the new boxes. */
  async setup(adminPassword, boxes) {
    const res = await request("POST", "/api/setup", { admin_password: adminPassword, boxes });
    return (res.boxes || []).map(normSecrets);
  },
  login(password) {
    return request("POST", "/api/login", { password });
  },
  logout() {
    return request("POST", "/api/logout", {});
  },
  /** POST /api/password: 400 when the new one is too short, 403 when `current` is wrong. */
  changePassword(current, password) {
    return request("POST", "/api/password", { current, password });
  },
  /** The person keeps the password the installer generated: the panel stops offering to change it. */
  keepPassword() {
    return request("POST", "/api/password/keep", {});
  },
  dismissOnboarding() {
    return request("POST", "/api/onboarding/dismiss", {});
  },
  /** Returns the new box's connection details. */
  async createBox(name, purpose) {
    return normSecrets(await request("POST", "/api/boxes", { name, purpose }));
  },
  /** PATCH /api/boxes/<box>: any of {purpose, autonomy, idle_sleep_minutes, show_pointer, notes, sites, chrome_profile,
   *  chrome_sync}; null resets the idle limit. The two chrome_* restart the box's browser (logins are kept). */
  updateBox(name, changes) {
    return request("PATCH", `/api/boxes/${enc(name)}`, changes);
  },
  deleteBox(name, purge) {
    return request("DELETE", `/api/boxes/${enc(name)}${purge ? "?purge=1" : ""}`);
  },
  /** Wipe the box (logins, cookies, downloads) and bring it back empty: same name, settings, password, ports. */
  resetBox(name) {
    return request("POST", `/api/boxes/${enc(name)}/reset`, {});
  },
  /** action: "start" | "stop" | "revive" */
  lifecycle(name, action) {
    return request("POST", `/api/boxes/${enc(name)}/${action}`, {});
  },
  async secrets(name) {
    return normSecrets(await request("GET", `/api/boxes/${enc(name)}/secrets`));
  },
  /** Box secrets: names, kinds and sites (never values), and the agents' open requests for this box. */
  async vault(box) {
    const res = await request("GET", `/api/boxes/${enc(box)}/vault`);
    return {
      secrets: (res.secrets || []).map((x) => ({
        name: String(x.name),
        kind: x.kind === "linked" ? "linked" : "stored",
        sites: Array.isArray(x.sites) ? x.sites.map(String) : [],
        any_site: x.any_site === true,
        updated: Number(x.updated) || 0,
      })),
      requests: (res.requests || []).map(normRequest),
      status: normVaultStatus(res.vault),
    };
  },
  /** The box's sensitive actions, newest first. */
  async events(box, limit = 50) {
    const res = await request("GET", `/api/boxes/${enc(box)}/events?limit=${Number(limit) || 50}`);
    return (res.events || []).map(normAlert);
  },
  /** Unlock box secrets protected by a passphrase (not the panel password). 403: wrong passphrase. */
  async unlockVault(passphrase, autoLockMinutes) {
    const body = { passphrase };
    if (Number.isInteger(autoLockMinutes)) body.auto_lock_minutes = autoLockMinutes;
    return normVaultStatus(await request("POST", "/api/vault/unlock", body));
  },
  async lockVault() {
    return normVaultStatus(await request("POST", "/api/vault/lock", {}));
  },
  /** Store or replace a secret. The value travels in this body only and is never sent back. */
  putSecret(box, name, value, sites, anySite) {
    return request("PUT", `/api/boxes/${enc(box)}/vault/${enc(name)}`, anySite ? { value, any_site: true } : { value, sites });
  },
  deleteSecret(box, name) {
    return request("DELETE", `/api/boxes/${enc(box)}/vault/${enc(name)}`);
  },
  dismissSecretRequest(box, name) {
    return request("DELETE", `/api/boxes/${enc(box)}/secret-requests/${enc(name)}`);
  },
  /**
   * How to connect an agent to the whole installation: the single MCP server and its commands, one per
   * client. Works with no boxes.
   */
  async agent() {
    const res = await request("GET", "/api/agent");
    const commands = normCommands(res.commands);
    const mcpUrl = String(res.mcp_url || "");
    return {
      agentToken: String(res.agent_token || ""),
      mcpUrl,
      server: String(res.server || ""),
      commands,
    };
  },
  /** PNG blob of the box screen, `width` pixels wide. */
  screenshot(name, width, signal) {
    return request("GET", `/api/boxes/${enc(name)}/screenshot.png?w=${Number(width) || 480}`, undefined, {
      raw: true,
      signal,
    });
  },
  /** JPEG blob of the tab an agent session used last: captured from Chromium, so it shows even under other windows. */
  sessionShot(name, sid, width, signal) {
    return request("GET", `/api/boxes/${enc(name)}/sessions/${enc(sid)}/screenshot.jpg?w=${Number(width) || 320}`, undefined, {
      raw: true,
      signal,
    });
  },
  vncUrl(name) {
    const scheme = window.location.protocol === "https:" ? "wss:" : "ws:";
    return `${scheme}//${window.location.host}/api/boxes/${enc(name)}/vnc`;
  },
  /** Tell the server this viewer could not connect and where it stopped (it is only logged there). */
  viewerStuck(name, detail) {
    return request("POST", `/api/boxes/${enc(name)}/viewer/stuck`, detail);
  },
  viewerPath(name) {
    return `/viewer/${enc(name)}`;
  },
  // settings.json (docs/settings.md): the panel session only.
  settings() {
    return request("GET", "/api/settings");
  },
  saveSettingsText(text) {
    return request("PUT", "/api/settings", { text });
  },
  setSettings(set, unset = [], box = null) {
    return request("PUT", "/api/settings", box ? { set, unset, box } : { set, unset });
  },
  validateSettings(text) {
    return request("POST", "/api/settings/validate", { text });
  },
  // The latest release this browser learned from GitHub, so agents hear about it too (docs/updating.md).
  updateSeen(version, url) {
    return request("PUT", "/api/update-seen", { version, url });
  },
  // The activity log: one line per agent tool call, never content (docs/settings.md, "Activity log").
  activity(filters = {}) {
    return request("GET", `/api/activity?${activityQuery(filters)}`);
  },
  activityDownloadPath(filters = {}) {
    return `/api/activity.jsonl?${activityQuery(filters)}`;
  },
  clearActivity(box) {
    return request("DELETE", `/api/activity${box ? `?box=${enc(box)}` : ""}`);
  },
};

function activityQuery(f) {
  const q = new URLSearchParams();
  for (const key of ["box", "agent", "tool", "since", "limit"]) if (f[key]) q.set(key, String(f[key]));
  if (f.errors) q.set("errors", "1");
  return q.toString();
}
