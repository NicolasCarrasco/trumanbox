import { expect, test } from 'claude-code/testing'

import {
  ago,
  baseUrl,
  fromBase64,
  joinBase64,
  parseState,
  pickBoxes,
  pngSize,
  rdpAddress,
  boxOfTool,
  containerName,
  isLocal,
  readToken,
  thumbCells,
  toBase64,
  viewerUrl,
} from '../hooks/bay'

// A 1x1 PNG.
const PIXEL =
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=='

const STATE = JSON.stringify({
  version: '0.1.0',
  setup_done: true,
  boxes: [
    {
      name: 'qa',
      purpose: 'Clean browser',
      index: 2,
      rdp_port: 3391,
      status: { up: false, stopped: false, display: true, browser: false, rdp: true },
      sessions: [],
      focus: null,
    },
    {
      name: 'work',
      purpose: 'Work account',
      index: 1,
      rdp_port: 3390,
      status: { up: true, stopped: false, display: true, browser: true, rdp: true },
      sessions: [
        { id: 'a', client: 'claude-code', windows: 2, last_used: 1_700_000_000, has_focus: true },
      ],
      focus: { who: 'claude-code', kind: 'agent', reason: 'requested by the session', until: 1_700_000_600, session: 'a' },
    },
    { name: 'Not A Box', index: 3 },
    {
      name: 'off',
      purpose: '',
      index: 4,
      rdp_port: 3393,
      status: { up: false, stopped: true, display: false, browser: false, rdp: false },
      sessions: [],
      focus: { who: '', kind: 'person', reason: 'person in the viewer', until: 1_700_000_600, session: null },
    },
  ],
})

test('the state document is read as boxes, in index order', async () => {
  const bay = parseState(STATE)

  expect(bay.boxes.map(box => box.name)).toEqual(['work', 'qa', 'off'])
  expect(bay.boxes[0]?.state).toBe('up')
  expect(bay.boxes[0]?.focus).toBe('claude-code')
  expect(bay.boxes[0]?.sessions[0]?.lastUsedAt).toBe(1_700_000_000_000)
  expect(bay.boxes[1]?.state).toBe('degraded')
  expect(bay.boxes[1]?.statusText).toBe('browser down')
  expect(bay.boxes[2]?.statusText).toBe('stopped')
  expect(bay.boxes[2]?.focus).toBe('a person')
  expect(pickBoxes(bay.boxes, ['qa']).map(box => box.name)).toEqual(['qa'])
  expect(() => parseState('{"ok":true}')).toThrow()
})

test('addresses are spelled for the surface that draws them', async () => {
  const base = baseUrl('http://127.0.0.1:6900/')
  const work = parseState(STATE).boxes[0]

  expect(base).toBe('http://127.0.0.1:6900')
  expect(baseUrl('')).toBe('http://localhost:6900')
  expect(viewerUrl(base, 'work', false)).toBe('http://127.0.0.1:6900/viewer/work')
  expect(viewerUrl(base, 'work', true)).toBe('http://localhost:6900/viewer/work')
  expect(work === undefined ? null : rdpAddress(base, work)).toBe('localhost:3390')
})

test('a tool name says which box it drives', async () => {
  expect(boxOfTool('mcp__trumanbox-work__browser_click')).toBe('work')
  expect(boxOfTool('mcp__plugin_trumanbox_trumanbox-qa-2__box_info')).toBe('qa-2')
  expect(boxOfTool('mcp__trumanbox__box_info')).toBe('')
  expect(boxOfTool('mcp__trumanbox__browser_click', 'work')).toBe('work')
  expect(boxOfTool('mcp__plugin_trumanbox_trumanbox__screen_capture', 'qa-2')).toBe('qa-2')
  expect(boxOfTool('mcp__trumanbox__boxes_list', undefined)).toBe('')
  expect(boxOfTool('mcp__trumanbox__box_info', 'Not A Name')).toBe('')
  expect(boxOfTool('mcp__trumanbox-work__browser_click', 'other')).toBe('work')
  expect(boxOfTool('mcp__github__create_issue', 'work')).toBe(null)
  expect(boxOfTool('mcp__github__create_issue')).toBe(null)
  expect(boxOfTool('Bash')).toBe(null)
})

test('a picture is measured, joined and fitted', async () => {
  const bytes = fromBase64(PIXEL)
  const halves = [toBase64(bytes.subarray(0, 31)), toBase64(bytes.subarray(31))]

  expect(pngSize(PIXEL)).toEqual({ width: 1, height: 1 })
  expect(pngSize(toBase64(new TextEncoder().encode('<html>not a picture</html>')))).toBe(null)
  expect(joinBase64(halves)).toBe(PIXEL)
  expect(thumbCells({ width: 1280, height: 800 }, 60)).toEqual({ columns: 40, rows: 13 })
  expect(thumbCells({ width: 1280, height: 800 }, 30)).toEqual({ columns: 30, rows: 9 })
})

test('ages are short', async () => {
  expect(ago(null, 0)).toBe('')
  expect(ago(1000, 2000)).toBe('now')
  expect(ago(0, 40_000)).toBe('40s')
  expect(ago(0, 720_000)).toBe('12m')
  expect(ago(0, 3 * 3_600_000)).toBe('3h')
})

const box = (status: Record<string, boolean>) =>
  parseState(
    JSON.stringify({
      version: '0.1.0',
      setup_done: true,
      boxes: [{ name: 'work', index: 1, rdp_port: 3390, status, sessions: [], focus: null }],
    }),
  ).boxes[0]

test('a sleeping box is asleep, not down', async () => {
  const asleep = box({ up: false, stopped: false, asleep: true, display: true, browser: false, rdp: true })

  expect(asleep?.state).toBe('asleep')
  expect(asleep?.statusText).toBe('sleeping · wakes on use')

  expect(
    box({ up: false, stopped: false, asleep: true, fresh: true, display: true, browser: false, rdp: true })?.statusText,
  ).toBe('ready · wakes on first use')

  // Asleep with something else missing is still a problem worth showing.
  const noRdp = box({ up: false, stopped: false, asleep: true, display: true, browser: false, rdp: false })

  expect(noRdp?.state).toBe('degraded')
  expect(noRdp?.statusText).toBe('sleeping · rdp down')

  // An older TrumanBox sends no `asleep`: its stopped browser reads as before.
  const old = box({ up: false, stopped: false, display: true, browser: false, rdp: true })

  expect(old?.statusText).toBe('browser down')
  // Stopped wins, and a browser that answers is not asleep whatever the flag says.
  expect(box({ up: false, stopped: true, asleep: true, display: false, browser: false, rdp: false })?.statusText).toBe('stopped')
  expect(box({ up: true, stopped: false, asleep: true, display: true, browser: true, rdp: true })?.state).toBe('up')
})

test('the token is only looked for where it can be', async () => {
  expect(isLocal('http://localhost:6900')).toBe(true)
  expect(isLocal('http://127.0.0.1:16900')).toBe(true)
  expect(isLocal('http://[::1]:6900')).toBe(true)
  expect(isLocal('https://boxes.example.com')).toBe(false)
  expect(isLocal('http://localhost.example.com:6900')).toBe(false)

  expect(readToken('tb_0123456789abcdefghij\n')).toBe('tb_0123456789abcdefghij')
  expect(readToken('a warning line\nkb_0123456789abcdefghij\n\n')).toBe('tb_0123456789abcdefghij')
  expect(readToken('')).toBe(null)
  expect(readToken('Error: No such container: trumanbox')).toBe(null)

  expect(containerName(undefined)).toBe('trumanbox')
  expect(containerName(' trumanbox-dev ')).toBe('trumanbox-dev')
  expect(containerName('--privileged')).toBe(null)
  expect(containerName('a b')).toBe(null)
})
