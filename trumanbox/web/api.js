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
    client: String(s.client || "agent"),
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
    sessions: (raw.sessions || []).map(normSession),
    focus: normFocus(raw.focus),
    // Box memory: what the person wrote and what TrumanBox learned (absent on an older daemon).
    notes: typeof raw.notes === "string" ? raw.notes : null,
    sites: Array.isArray(raw.sites) ? raw.sites.map(String) : null,
    seenSites: (raw.seen_sites || []).map((s) => String(s.site)),
    logins: (raw.logins || []).map((l) => ({ site: String(l.site), state: String(l.state), expires: l.expires || null, why: String(l.why || "") })),
  };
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
    boxes,
  };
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
  /** PATCH /api/boxes/<box>: any of {purpose, autonomy, idle_sleep_minutes, show_pointer, notes, sites}; null resets the idle limit. */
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
  vncUrl(name) {
    const scheme = window.location.protocol === "https:" ? "wss:" : "ws:";
    return `${scheme}//${window.location.host}/api/boxes/${enc(name)}/vnc`;
  },
  viewerPath(name) {
    return `/viewer/${enc(name)}`;
  },
};
