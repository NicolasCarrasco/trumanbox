import type { EngineInterface, Register, RenderSurface } from 'claude-code'

import {
  ago,
  baseUrl,
  byteLength,
  joinBase64,
  parseState,
  pickBoxes,
  pngSize,
  rdpAddress,
  reviveUrl,
  screenshotUrl,
  boxOfTool,
  containerName,
  isLocal,
  readToken,
  stateUrl,
  thumbCells,
  viewerUrl,
} from './bay'
import type { Bay, BoxInfo } from './bay'

const PANE = 'trumanbox'
// Pixels asked of the screenshot route: enough for a 40-cell box.
const THUMB_WIDTH = 320
// One tree's Images may hold 2 MiB together; stay well inside it.
const THUMB_BYTES = 400_000
const TREE_BYTES = 1_500_000

type View =
  | { kind: 'loading' }
  | { kind: 'no-token' }
  | { kind: 'down' }
  | { kind: 'unauthorized' }
  | { kind: 'error'; detail: string }
  | { kind: 'ok'; bay: Bay }

type Thumb = { png: string; width: number; height: number; bytes: number }

// Where the token in use came from. A saved one is the person's choice and is
// kept; one that was looked up is looked up again when TrumanBox refuses it.
type TokenSource = 'saved' | 'env' | 'container' | 'none'

// A lookup that found nothing is not repeated on every refresh.
const LOOKUP_EVERY_MS = 30_000

type Session = {
  base: string
  token: string
  tokenSource: TokenSource
  lookedUpAt: number | null
  headers: { authorization: string }
  wanted: string[]
  panel: 'auto' | 'always' | 'manual'
  hasThumbs: boolean
  everyMs: number
  view: View
  thumbs: Map<string, Thumb>
  lastTool: Map<string, { tool: string; at: number }>
  isOpen: boolean
  hasOpenedItself: boolean
  isBusy: boolean
  isAskedAgain: boolean
  round: number
  /**
   * The round of the last drawing that had a place for pictures: nothing is
   * fetched for a pane that is not showing them.
   */
  drewPicturesAt: number
  timer: { cancel: () => void } | undefined
  pending: { cancel: () => void } | undefined
}

/**
 * The agent token when the plugin's settings hold none (a `--plugin-dir` run,
 * or before /trumanbox:connect): the TRUMANBOX_TOKEN variable, then, for a
 * TrumanBox on this machine, its own container (`docker exec <container>
 * trumanbox token`, the container named by TRUMANBOX_CONTAINER or `trumanbox`).
 */
async function lookUpToken($: EngineInterface, s: Session): Promise<void> {
  const now = await $.clock.now()

  if (s.lookedUpAt !== null && now - s.lookedUpAt < LOOKUP_EVERY_MS) return
  s.lookedUpAt = now
  const use = (token: string, source: TokenSource) => {
    s.token = token
    s.tokenSource = source
    s.headers = { authorization: `Bearer ${token}` }
  }

  try {
    const given = readToken((await $.env.get('TRUMANBOX_TOKEN')) ?? '')

    if (given !== null) return use(given, 'env')
  } catch {
    // No environment to read here: the container is asked next.
  }

  if (!isLocal(s.base)) return
  try {
    const container = containerName(await $.env.get('TRUMANBOX_CONTAINER').catch(() => ''))

    if (container === null) return
    const asked = await $.process.run(
      ['docker', 'exec', container, 'trumanbox', 'token'],
      { timeoutMs: 4000 },
    )
    const found = asked.exitCode === 0 ? readToken(asked.stdout) : null

    if (found !== null) use(found, 'container')
  } catch {
    // No Docker, no such container, or processes are not allowed here.
  }
}

async function loadState($: EngineInterface, s: Session): Promise<View> {
  if (s.token === '') await lookUpToken($, s)

  if (s.token === '') return { kind: 'no-token' }
  try {
    const answer = await $.http.fetch(stateUrl(s.base), {
      headers: s.headers,
      timeoutMs: 4000,
    })

    if (answer.status === 401 || answer.status === 403) {
      // A token that was looked up may have been rotated: look again next time.
      if (s.tokenSource !== 'saved') {
        s.token = ''
        s.tokenSource = 'none'
      }

      return { kind: 'unauthorized' }
    }

    if (!answer.ok) return { kind: 'error', detail: `HTTP ${answer.status}` }
    try {
      return { kind: 'ok', bay: parseState(answer.text) }
    } catch {
      return { kind: 'error', detail: 'unexpected answer from /api/state' }
    }
  } catch {
    // Refused, timed out, or the organization's web policy said no.
    return { kind: 'down' }
  }
}

async function loadThumb($: EngineInterface, s: Session, box: string) {
  try {
    const feed = $.http.stream(
      screenshotUrl(s.base, box, THUMB_WIDTH),
      { headers: s.headers, timeoutMs: 8000 },
      { as: 'bytes' },
    )
    const pieces: string[] = []

    for await (const piece of feed) {
      if (piece.base64 !== undefined) pieces.push(piece.base64)
    }
    const answer = await feed.result
    const png = answer.ok ? joinBase64(pieces) : ''
    const size = pngSize(png)
    const bytes = byteLength(png)

    // Anything that is not a whole small PNG leaves the row text-only.
    if (size === null || bytes > THUMB_BYTES) s.thumbs.delete(box)
    else s.thumbs.set(box, { png, ...size, bytes })
  } catch {
    s.thumbs.delete(box)
  }
}

const shown = (s: Session, bay: Bay): BoxInfo[] => pickBoxes(bay.boxes, s.wanted)

// A sleeping box's screen is up and empty: there is nothing to picture.
const hasScreen = (box: BoxInfo): boolean =>
  box.state !== 'down' && box.state !== 'asleep'

async function refresh(
  $: EngineInterface,
  s: Session,
  only?: string,
): Promise<void> {
  if (s.isBusy) {
    s.isAskedAgain = true

    return
  }
  s.isBusy = true
  try {
    const view = await loadState($, s)

    s.view = view
    $.ui.invalidate('ui.render')

    if (view.kind !== 'ok') {
      s.thumbs.clear()

      return
    }
    const boxes = shown(s, view.bay)

    for (const name of [...s.thumbs.keys()]) {
      if (!boxes.some(box => box.name === name && hasScreen(box))) {
        s.thumbs.delete(name)
      }
    }

    if (!s.hasThumbs || s.drewPicturesAt < s.round - 3) return
    const due = boxes.filter(
      box =>
        hasScreen(box) &&
        (box.name === only ||
          !s.thumbs.has(box.name) ||
          box.sessions.length > 0 ||
          s.round % 4 === 0),
    )

    for (const box of due) await loadThumb($, s, box.name)
    $.ui.invalidate('ui.render')
  } finally {
    s.round += 1
    s.isBusy = false
  }

  if (s.isAskedAgain) {
    s.isAskedAgain = false
    await refresh($, s)
  }
}

async function open($: EngineInterface, s: Session): Promise<boolean> {
  try {
    if ((await $.session.surfaces()).length === 0) return false
    await $.ui.open({ id: PANE, title: 'TrumanBox' })
  } catch {
    return false
  }
  s.isOpen = true
  s.timer ??= $.clock.every(s.everyMs, () => {
    if (s.isOpen) void refresh($, s)
  })
  void refresh($, s)

  return true
}

const thumbNote = (s: Session, box: string, isWanted: boolean): string => {
  const thumb = s.thumbs.get(box)

  if (!isWanted) return ''

  return thumb === undefined
    ? ', no thumbnail'
    : `, thumbnail ${thumb.width}x${thumb.height} px (${Math.ceil(thumb.bytes / 1024)} KB)`
}

const summary = (s: Session, withThumbs = false): string => {
  if (s.view.kind === 'ok') {
    const boxes = shown(s, s.view.bay)

    return boxes.length === 0
      ? `trumanbox at ${s.base}: no boxes yet.`
      : `trumanbox at ${s.base}:\n${boxes
          .map(
            box =>
              `- ${box.name}: ${box.statusText}, ${box.sessions.length} session(s)${thumbNote(s, box.name, withThumbs)}`,
          )
          .join('\n')}`
  }

  return s.view.kind === 'no-token'
    ? 'TrumanBox: no agent token found. Run /trumanbox:connect.'
    : s.view.kind === 'unauthorized'
      ? `trumanbox at ${s.base} refused the agent token. Run /trumanbox:connect.`
      : `trumanbox is not answering at ${s.base}. Run /trumanbox:setup.`
}

export const register: Register = (on, options) => {
  const token = typeof options['token'] === 'string' ? options['token'].trim() : ''
  const seconds =
    typeof options['refresh_seconds'] === 'number' ? options['refresh_seconds'] : 5
  const s: Session = {
    base: baseUrl(options['url']),
    token,
    tokenSource: token === '' ? 'none' : 'saved',
    lookedUpAt: null,
    headers: { authorization: `Bearer ${token}` },
    wanted: Array.isArray(options['boxes'])
      ? options['boxes'].map(name => String(name).trim()).filter(name => name !== '')
      : [],
    panel:
      options['panel'] === 'always' || options['panel'] === 'manual'
        ? options['panel']
        : 'auto',
    hasThumbs: options['thumbnails'] !== false,
    everyMs: Math.max(2, Math.min(120, seconds)) * 1000,
    view: { kind: 'loading' },
    thumbs: new Map(),
    lastTool: new Map(),
    isOpen: false,
    hasOpenedItself: false,
    isBusy: false,
    isAskedAgain: false,
    round: 0,
    drewPicturesAt: -1,
    timer: undefined,
    pending: undefined,
  }
  const base = s.base

  on('session.start', async ($, e, next) => {
    try {
      await $.command.register({
        name: 'trumanbox',
        description: 'Show the TrumanBox panel: each box, its screen and who is using it',
        argumentHint: '[close | check]',
        immediate: true,
      })
    } catch {
      // The name is taken: the pane still opens by itself.
    }

    if (s.panel === 'always') void open($, s)

    return next(e)
  })

  on('command.run', { command: 'trumanbox' }, async ($, e) => {
    if (e.args.trim() === 'close') {
      s.isOpen = false
      await $.ui.close({ id: PANE })

      return {}
    }

    if (e.args.trim() === 'check') {
      // What the panel would show, in words: for when it shows nothing.
      const view = await loadState($, s)

      s.view = view

      if (view.kind === 'ok') {
        for (const box of shown(s, view.bay)) await loadThumb($, s, box.name)
      }

      return { text: summary(s, true) }
    }

    if (await open($, s)) return {}
    // Nothing draws here (a -p run): say it in words instead.
    s.view = await loadState($, s)

    return { text: summary(s) }
  })

  on('ui.close', ($, e, next) => {
    if (e.id === PANE) s.isOpen = false

    return next(e)
  })

  on('tool.call', async ($, e, next) => {
    const tool = String(e.tool)
    // The call's arguments: `box` says which box the single server acts in.
    const call = e as { box?: unknown; input?: { box?: unknown } }
    const box = boxOfTool(tool, call.box ?? call.input?.box)

    if (box === null) return next(e)

    if (s.panel === 'auto' && !s.isOpen && !s.hasOpenedItself) {
      s.hasOpenedItself = true
      void open($, s)
    }
    const ran = await next(e)

    try {
      s.lastTool.set(box, {
        tool: tool.replace(/^mcp__.+?__/, ''),
        at: await $.clock.now(),
      })

      if (s.isOpen) {
        // A run of calls redraws once, shortly after the last of them.
        s.pending?.cancel()
        s.pending = $.clock.after(400, () => void refresh($, s, box))
      }
    } catch {
      // The panel is a view: it never stands in the way of the call.
    }

    return ran
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Text, Button, Link, Image } = $.ui.resolve(e)
    const surface: RenderSurface = e.surface
    const isStrict = surface !== 'terminal'
    const columns = Math.max(20, e.props.bodyColumns)
    const now = await $.clock.now()

    const again = (
      <Button key="refresh" label="Refresh" onPress={() => refresh($, s)} />
    )

    const view = s.view

    if (view.kind !== 'ok') {
      const [headline, hint] =
        view.kind === 'loading'
          ? ['Looking for TrumanBox...', base]
          : view.kind === 'no-token'
            ? ['No agent token found.', 'Run /trumanbox:connect to fetch it and register the boxes (or set TRUMANBOX_TOKEN).']
            : view.kind === 'unauthorized'
              ? ['TrumanBox refused the agent token.', 'Run /trumanbox:connect to fetch the current one.']
              : view.kind === 'error'
                ? [`trumanbox answered: ${view.detail}`, base]
                : ['TrumanBox is not running.', `Nothing answers at ${base}. Run /trumanbox:setup to install and start it.`]

      if (e.props.placement === 'widget') return <Text dimColor>{headline}</Text>

      return (
        <Box flexDirection="column" rowGap={1}>
          <Text bold>{headline}</Text>
          <Text dimColor>{hint}</Text>
          {again}
        </Box>
      )
    }

    const boxes = shown(s, view.bay)
    const busy = boxes.filter(box => box.sessions.length > 0).length

    if (e.props.placement === 'widget') {
      return (
        <Text>
          trumanbox: {boxes.length} {boxes.length === 1 ? 'box' : 'boxes'}, {busy} in use
        </Text>
      )
    }

    // VS Code and the mobile apps draw an Image's alt only, and the rows above
    // the prompt are too few for pictures.
    const hasPictures =
      s.hasThumbs &&
      (surface === 'terminal' || surface === 'desktop') &&
      e.props.placement !== 'inline'

    if (hasPictures) s.drewPicturesAt = s.round
    let budget = TREE_BYTES

    const card = (box: BoxInfo) => {
      const color =
        box.state === 'up' ? 'success' : box.state === 'down' ? 'error' : 'warning'
      const thumb = hasPictures ? s.thumbs.get(box.name) : undefined
      const rdp = rdpAddress(base, box)
      const mine = s.lastTool.get(box.name)
      const rows = []

      rows.push(
        <Box flexDirection="row" columnGap={1}>
          {box.state === 'asleep' ? <Text dimColor>○</Text> : <Text color={color}>●</Text>}
          <Text bold>{box.name}</Text>
          <Text dimColor>{box.statusText}</Text>
        </Box>,
      )

      if (box.purpose !== '') {
        rows.push(
          <Text dimColor wrap="truncate-end">
            {box.purpose}
          </Text>,
        )
      }

      if (thumb !== undefined && thumb.bytes <= budget) {
        budget -= thumb.bytes
        rows.push(
          <Image
            source={{ png: thumb.png }}
            {...thumbCells(thumb, columns - 2)}
            alt={`${box.name} screen`}
          />,
        )
      }
      rows.push(
        <Text>
          {box.sessions.length === 0
            ? 'free'
            : `${box.sessions.length} ${box.sessions.length === 1 ? 'session' : 'sessions'}`}
          {box.focus === null ? '' : ` · screen held by ${box.focus}`}
        </Text>,
      )

      for (const session of box.sessions.slice(0, 6)) {
        const parts = [
          session.client,
          session.windows === null
            ? ''
            : `${session.windows} ${session.windows === 1 ? 'window' : 'windows'}`,
          ago(session.lastUsedAt, now),
          session.hasFocus ? 'has the screen' : '',
        ]

        rows.push(
          <Text dimColor wrap="truncate-end">
            {`  ${parts.filter(part => part !== '').join(' · ')}`}
          </Text>,
        )
      }

      if (mine !== undefined) {
        rows.push(
          <Text dimColor wrap="truncate-end">
            {`  this conversation: ${mine.tool} ${ago(mine.at, now)}`}
          </Text>,
        )
      }
      const actions = [
        <Link href={viewerUrl(base, box.name, isStrict)} label="Open viewer" />,
      ]

      if (rdp !== null) {
        actions.push(
          <Button
            key={`rdp:${box.name}`}
            label={`Copy RDP ${rdp}`}
            onPress={async press => {
              const copied = await $.ui.copy({ text: rdp, surface: press.surface })

              $.ui.toast(
                copied.isCopied
                  ? `Copied ${rdp}. The box's password is in the TrumanBox panel.`
                  : `RDP address: ${rdp}`,
              )
            }}
          />,
        )
      }

      if (box.state !== 'up') {
        actions.push(
          <Button
            key={`revive:${box.name}`}
            label={box.state === 'asleep' ? 'Wake' : 'Revive'}
            onPress={async () => {
              const answer = await $.http
                .fetch(reviveUrl(base, box.name), {
                  method: 'POST',
                  headers: s.headers,
                  timeoutMs: 25_000,
                })
                .catch(() => undefined)

              $.ui.toast(
                answer?.ok === true
                  ? `${box.name}: ${box.state === 'asleep' ? 'awake' : 'revived'}`
                  : `${box.name}: could not ${box.state === 'asleep' ? 'wake' : 'revive'} it`,
              )
              await refresh($, s, box.name)
            }}
          />,
        )
      }
      rows.push(
        <Box flexDirection="row" columnGap={2} flexWrap="wrap">
          {actions}
        </Box>,
      )

      return <Box flexDirection="column">{rows}</Box>
    }

    return (
      <Box flexDirection="column" rowGap={1}>
        <Box flexDirection="row" columnGap={1}>
          <Text bold>TrumanBox</Text>
          <Text dimColor>
            {boxes.length} {boxes.length === 1 ? 'box' : 'boxes'}
            {view.bay.version === '' ? '' : ` · v${view.bay.version}`}
          </Text>
        </Box>
        {boxes.length === 0 ? (
          <Text dimColor>
            {view.bay.isSetupDone
              ? 'No boxes yet. Add one in the panel, then run /trumanbox:connect.'
              : 'Open the panel to finish the first-run setup.'}
          </Text>
        ) : (
          boxes.map(card)
        )}
        <Box flexDirection="row" columnGap={2}>
          <Link href={viewerUrl(base, '', isStrict).replace(/\/viewer\/$/, '/')} label="Open panel" />
          {again}
        </Box>
      </Box>
    )
  })
}
