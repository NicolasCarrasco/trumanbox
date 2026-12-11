// Plain functions the pane is built on: no `$`, no engine types, so the same
// file runs under `claude plugin test` and under plain Node against a live
// TrumanBox (see ../tests/live-check.mjs).

export type BoxState = 'up' | 'asleep' | 'degraded' | 'down' | 'unknown'

export type BoxSession = {
  id: string
  client: string
  windows: number | null
  /** Milliseconds since the epoch, or null when the API did not say. */
  lastUsedAt: number | null
  hasFocus: boolean
}

export type BoxInfo = {
  name: string
  purpose: string
  index: number | null
  rdpPort: number | null
  state: BoxState
  /** A few words for the row: "ready", "sleeping · wakes on use", "browser down", ... */
  statusText: string
  sessions: BoxSession[]
  /** Who holds the screen, or null. */
  focus: string | null
}

export type Bay = {
  version: string
  isSetupDone: boolean
  boxes: BoxInfo[]
}

const BOX_NAME = /^[a-z][a-z0-9-]{0,23}$/
const PARTS = ['display', 'browser', 'rdp'] as const

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const text = (value: unknown): string =>
  typeof value === 'string'
    ? value
    : typeof value === 'number'
      ? String(value)
      : ''

const whole = (value: unknown): number | null =>
  typeof value === 'number' && Number.isFinite(value) ? Math.trunc(value) : null

/** `http://localhost:6900/` and friends, as one spelling with no trailing slash. */
export const baseUrl = (raw: unknown): string => {
  const given = text(raw).trim()
  const withScheme = /^https?:\/\//i.test(given) ? given : `http://${given}`

  return (given === '' ? 'http://localhost:6900' : withScheme).replace(
    /\/+$/,
    '',
  )
}

export const stateUrl = (base: string): string => `${base}/api/state`

export const screenshotUrl = (base: string, box: string, width: number) =>
  `${base}/api/boxes/${encodeURIComponent(box)}/screenshot.png?w=${width}`

export const reviveUrl = (base: string, box: string): string =>
  `${base}/api/boxes/${encodeURIComponent(box)}/revive`

/**
 * The viewer link. The desktop app and VS Code only draw a `Link` to https or
 * to `http://localhost`, so a loopback address is spelled `localhost` for them.
 */
export const viewerUrl = (base: string, box: string, isStrict: boolean) => {
  const root = isStrict
    ? base.replace(/^http:\/\/(127\.0\.0\.1|\[::1\])(?=[:/]|$)/i, 'http://localhost')
    : base

  return `${root}/viewer/${encodeURIComponent(box)}`
}

const hostOf = (base: string): string => {
  const host = /^https?:\/\/(\[[^\]]+\]|[^/:]+)/i.exec(base)?.[1] ?? 'localhost'

  return host === '127.0.0.1' || host === '[::1]' ? 'localhost' : host
}

/** Whether that TrumanBox runs on this machine: only then can its container be asked for the token. */
export const isLocal = (base: string): boolean =>
  /^https?:\/\/(localhost|127\.0\.0\.1|\[::1\])(?=[:/]|$)/i.test(base)

/** The agent token in what `trumanbox token` printed (its last line), or null. */
export const readToken = (printed: string): string | null => {
  const last = printed
    .split('\n')
    .map(line => line.trim())
    .filter(line => line !== '')
    .pop()

  return last !== undefined && /^[A-Za-z0-9._~+/=-]{16,}$/.test(last) ? last : null
}

/** A Docker container name, or null: it becomes an argument of `docker exec`. */
export const containerName = (raw: unknown): string | null => {
  const name = text(raw).trim() || 'trumanbox'

  return /^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$/.test(name) ? name : null
}

/** What a person types into an RDP client: `localhost:3390`. */
export const rdpAddress = (base: string, box: BoxInfo): string | null =>
  box.rdpPort === null ? null : `${hostOf(base)}:${box.rdpPort}`

// The shapes read below are the contract in docs/ARCHITECTURE.md ("HTTP surface"):
//   status   {up, stopped, asleep, display, browser, rdp}   all booleans
//   sessions [{id, client, windows, last_used, has_focus}]   last_used in epoch seconds
//   focus    null | {who, kind: "person" | "agent", reason, until, session}

const readStatus = (raw: unknown): Pick<BoxInfo, 'state' | 'statusText'> => {
  if (!isRecord(raw)) return { state: 'unknown', statusText: 'unknown' }

  if (raw['stopped'] === true) return { state: 'down', statusText: 'stopped' }

  // Asleep: the browser is stopped on purpose to free memory, and the next use
  // starts it. Only what else is missing counts as down.
  const isAsleep = raw['asleep'] === true && raw['browser'] !== true
  const down = PARTS.filter(
    part => raw[part] !== true && !(isAsleep && part === 'browser'),
  )

  if (isAsleep) {
    // A new box has never started its browser: that is ready, not tired.
    const words = raw['fresh'] === true ? 'ready · wakes on first use' : 'sleeping · wakes on use'

    return down.length === 0
      ? { state: 'asleep', statusText: words }
      : { state: 'degraded', statusText: `sleeping · ${down.join(', ')} down` }
  }

  if (down.length === 0) return { state: 'up', statusText: 'ready' }

  return down.length === PARTS.length
    ? { state: 'down', statusText: 'starting' }
    : { state: 'degraded', statusText: `${down.join(', ')} down` }
}

const readSession = (raw: unknown): BoxSession | null => {
  if (!isRecord(raw)) return null
  const lastUsed = raw['last_used']

  return {
    id: text(raw['id']),
    client: (text(raw['client']) || 'agent').slice(0, 40),
    windows: whole(raw['windows']),
    lastUsedAt:
      typeof lastUsed === 'number' && lastUsed > 0 ? Math.round(lastUsed * 1000) : null,
    hasFocus: raw['has_focus'] === true,
  }
}

const readFocus = (raw: unknown): string | null => {
  if (!isRecord(raw)) return null
  const who = text(raw['who']).slice(0, 40)

  return who !== '' ? who : raw['kind'] === 'person' ? 'a person' : 'an agent'
}

const readBox = (raw: unknown): BoxInfo | null => {
  if (!isRecord(raw)) return null
  const name = text(raw['name'])

  // The name goes into URLs and server names: anything else is not a box.
  if (!BOX_NAME.test(name)) return null
  const sessions = (Array.isArray(raw['sessions']) ? raw['sessions'] : [])
    .map(readSession)
    .filter(session => session !== null)

  return {
    name,
    purpose: text(raw['purpose']).slice(0, 200),
    index: whole(raw['index']),
    rdpPort: whole(raw['rdp_port']),
    ...readStatus(raw['status']),
    sessions,
    focus: readFocus(raw['focus']),
  }
}

/** Reads the body of `GET /api/state`; throws on anything that is not one. */
export const parseState = (body: string): Bay => {
  const raw: unknown = JSON.parse(body)

  if (!isRecord(raw) || !Array.isArray(raw['boxes'])) {
    throw new Error('not a TrumanBox state document')
  }

  return {
    version: text(raw['version']),
    isSetupDone: raw['setup_done'] === true,
    boxes: raw['boxes']
      .map(readBox)
      .filter(box => box !== null)
      .sort((a, b) => (a.index ?? 0) - (b.index ?? 0)),
  }
}

/** Keeps the boxes the person listed; an empty list keeps all. */
export const pickBoxes = (boxes: BoxInfo[], wanted: readonly string[]): BoxInfo[] =>
  wanted.length === 0 ? boxes : boxes.filter(box => wanted.includes(box.name))

/**
 * The box a tool call drives. With the single server `trumanbox` (what /trumanbox:connect
 * registers) it is the call's `box` argument: `mcp__trumanbox__browser_click` with
 * `{box: "work"}` gives `work`. With a server per box it is in the server's name:
 * `mcp__trumanbox-work__...`. A TrumanBox tool that names no box (`boxes_list`) gives an
 * empty string; any other tool gives null.
 */
export const boxOfTool = (tool: string, box?: unknown): string | null => {
  const server = /^mcp__(.+?)__/.exec(tool)?.[1]

  if (server === undefined || !/trumanbox/i.test(server)) return null

  // `trumanbox`, or a plugin's `plugin_trumanbox_trumanbox`: the single server.
  const isSingle = /(^|[-_])trumanbox$/i.test(server)
  const named = /.*trumanbox[-_]([a-z][a-z0-9-]{0,23})$/i.exec(server)?.[1]?.toLowerCase()

  if (!isSingle && named !== undefined) return named

  return typeof box === 'string' && /^[a-z][a-z0-9-]{0,23}$/.test(box) ? box : ''
}

const ALPHABET =
  'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'

export const fromBase64 = (base64: string): Uint8Array => {
  const clean = base64.replace(/=+$/, '')
  const bytes = new Uint8Array(Math.floor((clean.length * 3) / 4))
  let bits = 0
  let held = 0
  let at = 0

  for (const letter of clean) {
    const value = ALPHABET.indexOf(letter)

    if (value < 0) continue
    held = (held << 6) | value
    bits += 6

    if (bits >= 8) {
      bits -= 8
      bytes[at++] = (held >> bits) & 0xff
    }
  }

  return bytes.subarray(0, at)
}

export const toBase64 = (bytes: Uint8Array): string => {
  let out = ''

  for (let at = 0; at < bytes.length; at += 3) {
    const a = bytes[at] ?? 0
    const b = bytes[at + 1] ?? 0
    const c = bytes[at + 2] ?? 0

    out += ALPHABET.charAt(a >> 2)
    out += ALPHABET.charAt(((a & 3) << 4) | (b >> 4))
    out += at + 1 < bytes.length ? ALPHABET.charAt(((b & 15) << 2) | (c >> 6)) : '='
    out += at + 2 < bytes.length ? ALPHABET.charAt(c & 63) : '='
  }

  return out
}

/**
 * One base64 string from the pieces of a streamed body. Each piece decodes by
 * itself, so joining the strings is only right when there is one.
 */
export const joinBase64 = (pieces: readonly string[]): string => {
  if (pieces.length <= 1) return pieces[0] ?? ''
  const parts = pieces.map(fromBase64)
  const joined = new Uint8Array(parts.reduce((sum, part) => sum + part.length, 0))
  let at = 0

  for (const part of parts) {
    joined.set(part, at)
    at += part.length
  }

  return toBase64(joined)
}

export const byteLength = (base64: string): number =>
  Math.floor((base64.replace(/=+$/, '').length * 3) / 4)

const PNG_SIGNATURE = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]

/** Width and height from a PNG's header, or null when the bytes are no PNG. */
export const pngSize = (
  base64: string,
): { width: number; height: number } | null => {
  const head = fromBase64(base64.slice(0, 44))

  if (head.length < 24) return null

  if (PNG_SIGNATURE.some((byte, at) => head[at] !== byte)) return null
  const read = (at: number) =>
    ((head[at] ?? 0) * 0x1000000) +
    ((head[at + 1] ?? 0) << 16) +
    ((head[at + 2] ?? 0) << 8) +
    (head[at + 3] ?? 0)
  const width = read(16)
  const height = read(20)

  return width > 0 && height > 0 && width <= 4096 && height <= 4096
    ? { width, height }
    : null
}

/**
 * The box of cells a thumbnail takes. A terminal stretches the picture over
 * the whole box and a cell is about twice as tall as wide, so the rows follow
 * from the picture's own shape.
 */
export const thumbCells = (
  size: { width: number; height: number },
  roomColumns: number,
): { columns: number; rows: number } => {
  const columns = Math.max(8, Math.min(40, Math.floor(roomColumns)))
  const rows = Math.round((columns * size.height) / size.width / 2)

  return { columns, rows: Math.max(2, Math.min(16, rows)) }
}

/** "now", "40s", "12m", "3h": how long ago, short enough for a row. */
export const ago = (then: number | null, now: number): string => {
  if (then === null) return ''
  const seconds = Math.max(0, Math.round((now - then) / 1000))

  if (seconds < 5) return 'now'

  if (seconds < 90) return `${seconds}s`

  return seconds < 5400
    ? `${Math.round(seconds / 60)}m`
    : `${Math.round(seconds / 3600)}h`
}
