import { expect, mock, test } from 'claude-code/testing'

const PANE = {
  plugin: 'trumanbox',
  component: 'Pane',
  requestId: 'trumanbox',
  viewport: { columns: 160, rows: 40 },
  props: {
    title: 'TrumanBox',
    isFocused: false,
    bodyColumns: 44,
    placement: 'dock',
    scroll: { offset: 0, bodyRows: 36 },
    view: {},
  },
} as const

const RUN = {
  command: 'trumanbox',
  args: '',
  origin: { kind: 'composer' },
  presentation: { isFullscreen: true, columns: 160 },
} as const

const SURFACES = ['terminal', 'desktop', 'vscode', 'mobile'] as const

// What `docker exec` answers, before each test says how it went.
const RAN = { exitCode: 0, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false }

const STATE = JSON.stringify({
  version: '0.1.0',
  setup_done: true,
  boxes: [
    {
      name: 'work',
      purpose: 'Work account',
      index: 1,
      rdp_port: 3390,
      status: { up: true, stopped: false, display: true, browser: true, rdp: true },
      sessions: [{ id: 'a', client: 'claude-code', windows: 2, last_used: 0, has_focus: true }],
      focus: { who: 'claude-code', kind: 'agent', reason: 'requested by the session', until: 600, session: 'a' },
    },
    {
      name: 'qa',
      purpose: '',
      index: 2,
      rdp_port: 3391,
      status: { up: false, stopped: false, display: true, browser: false, rdp: true },
      sessions: [],
      focus: null,
    },
  ],
})

test(
  'the pane lists each box on every surface, and copies its RDP address',
  { options: { token: 'secret', url: 'http://127.0.0.1:6900' } },
  async ($, on) => {
    const asked: { url: string; auth: string | undefined; method: string }[] = []
    const copied: string[] = []
    let opens = 0

    mock.clock(on)
    on('command.register', () => ({ value: { command: 'trumanbox' } }))
    on('session.surfaces', () => ({ value: ['terminal'] }))
    on('ui.open', () => {
      opens += 1

      return { value: { isPlaced: true } }
    })
    on('ui.toast', () => ({ value: undefined }))
    on('ui.copy', ($, e) => {
      copied.push(e.text)

      return { value: { isCopied: true } }
    })
    on('http.fetch', ($, e) => {
      asked.push({
        url: e.url,
        auth: e.init?.headers?.['authorization'],
        method: e.init?.method ?? 'GET',
      })

      return e.url.endsWith('/api/state')
        ? { value: { status: 200, ok: true, headers: {}, text: STATE } }
        : { value: { status: 200, ok: true, headers: {}, text: 'no picture here' } }
    })

    await $.command.run(RUN)
    expect(opens).toBe(1)

    for (const surface of SURFACES) {
      const ui = await $.ui.mount({ ...PANE, surface })

      await ui.press({ key: 'refresh' })
      expect(await ui.find({ type: 'Text', text: 'work' })).toBeDefined()
      expect(await ui.find({ type: 'Text', text: /browser down/ })).toBeDefined()
      expect(await ui.find({ type: 'Text', text: /1 session · screen held by claude-code/ })).toBeDefined()
      // A body that is no PNG leaves the rows text-only.
      expect(await ui.find({ type: 'Image' })).toBeUndefined()
      expect(await ui.find({ key: 'revive:work' })).toBeUndefined()
      await ui.press({ key: 'rdp:work' })
      await ui.press({ key: 'revive:qa' })
      await ui.unmount()
    }

    expect(copied).toEqual(SURFACES.map(() => 'localhost:3390'))
    expect(asked.every(one => one.auth === 'Bearer secret')).toBe(true)
    expect(asked.some(one => one.url === 'http://127.0.0.1:6900/api/boxes/work/screenshot.png?w=320')).toBe(true)
    expect(
      asked.filter(one => one.method === 'POST').map(one => one.url)[0],
    ).toBe('http://127.0.0.1:6900/api/boxes/qa/revive')
  },
)

test('with TrumanBox down the pane says how to start it', { options: { token: 'secret' } }, async ($, on) => {
  mock.clock(on)
  on('http.fetch', () => ({ deny: 'connection refused' }))

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...PANE, surface })

    await ui.press({ key: 'refresh' })
    expect(await ui.find({ type: 'Text', text: 'TrumanBox is not running.' })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: /\/trumanbox:setup/ })).toBeDefined()
    await ui.unmount()
  }
})

test('without a token anywhere the pane asks for /trumanbox:connect and calls nothing', async ($, on) => {
  let calls = 0
  const ran: string[] = []

  mock.clock(on)
  mock.env(on, {})
  on('process.run', ($, e) => {
    ran.push(e.argv.join(' '))

    return { value: { ...RAN, exitCode: 1, stderr: 'Error: No such container: trumanbox' } }
  })
  on('http.fetch', () => {
    calls += 1

    return { deny: 'no call is expected' }
  })

  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })

  await ui.press({ key: 'refresh' })
  expect(await ui.find({ type: 'Text', text: 'No agent token found.' })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /\/trumanbox:connect/ })).toBeDefined()
  expect(calls).toBe(0)
  // The container is asked once, not on every refresh.
  await ui.press({ key: 'refresh' })
  expect(ran).toEqual(['docker exec trumanbox trumanbox token'])
  await ui.unmount()
})

test('with no saved token the pane uses TRUMANBOX_TOKEN and asks nobody else', async ($, on) => {
  const auths: (string | undefined)[] = []
  let ran = 0

  mock.clock(on)
  mock.env(on, { TRUMANBOX_TOKEN: 'tb_from_the_environment_0001' })
  on('process.run', () => {
    ran += 1

    return { deny: 'not expected' }
  })
  on('http.fetch', ($, e) => {
    auths.push(e.init?.headers?.['authorization'])

    return { value: { status: 200, ok: true, headers: {}, text: STATE } }
  })

  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })

  await ui.press({ key: 'refresh' })
  expect(await ui.find({ type: 'Text', text: 'work' })).toBeDefined()
  expect(auths[0]).toBe('Bearer tb_from_the_environment_0001')
  expect(ran).toBe(0)
  await ui.unmount()
})

test(
  'with neither, a local TrumanBox is asked for its token through its container',
  { options: { url: 'http://127.0.0.1:16900' } },
  async ($, on) => {
    const auths: (string | undefined)[] = []
    const ran: string[] = []

    mock.clock(on)
    mock.env(on, { TRUMANBOX_CONTAINER: 'trumanbox-dev' })
    on('process.run', ($, e) => {
      ran.push(e.argv.join(' '))

      return { value: { ...RAN, stdout: 'tb_from_the_container_000001\n' } }
    })
    on('http.fetch', ($, e) => {
      auths.push(e.init?.headers?.['authorization'])

      return { value: { status: 200, ok: true, headers: {}, text: STATE } }
    })

    const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })

    await ui.press({ key: 'refresh' })
    expect(await ui.find({ type: 'Text', text: 'work' })).toBeDefined()
    expect(ran).toEqual(['docker exec trumanbox-dev trumanbox token'])
    expect(auths.every(auth => auth === 'Bearer tb_from_the_container_000001')).toBe(true)
    await ui.unmount()
  },
)

test(
  'a TrumanBox on another machine is never asked through Docker',
  { options: { url: 'https://boxes.example.com' } },
  async ($, on) => {
    let ran = 0

    mock.clock(on)
    mock.env(on, {})
    on('process.run', () => {
      ran += 1

      return { deny: 'not expected' }
    })
    on('http.fetch', () => ({ deny: 'no call is expected' }))

    const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })

    await ui.press({ key: 'refresh' })
    expect(await ui.find({ type: 'Text', text: 'No agent token found.' })).toBeDefined()
    expect(ran).toBe(0)
    await ui.unmount()
  },
)

const SLEEPING = JSON.stringify({
  version: '0.1.0',
  setup_done: true,
  boxes: [
    {
      name: 'work',
      purpose: '',
      index: 1,
      rdp_port: 3390,
      status: { up: false, stopped: false, asleep: true, display: true, browser: false, rdp: true },
      sessions: [],
      focus: null,
    },
  ],
})

test('a sleeping box says so, offers to wake it and gets no thumbnail', { options: { token: 'secret' } }, async ($, on) => {
  const asked: string[] = []

  mock.clock(on)
  on('ui.toast', () => ({ value: undefined }))
  on('http.fetch', ($, e) => {
    asked.push(`${e.init?.method ?? 'GET'} ${e.url}`)

    return { value: { status: 200, ok: true, headers: {}, text: SLEEPING } }
  })

  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })

  await ui.press({ key: 'refresh' })
  expect(await ui.find({ type: 'Text', text: 'sleeping · wakes on use' })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /down/ })).toBeUndefined()
  expect((await ui.find({ key: 'revive:work' }))?.props['label']).toBe('Wake')
  await ui.press({ key: 'revive:work' })
  expect(asked.some(one => one === 'POST http://localhost:6900/api/boxes/work/revive')).toBe(true)
  expect(asked.some(one => one.includes('screenshot.png'))).toBe(false)
  await ui.unmount()
})

test('a refused token is told apart from a stopped TrumanBox', { options: { token: 'old' } }, async ($, on) => {
  mock.clock(on)
  on('http.fetch', () => ({ value: { status: 401, ok: false, headers: {}, text: '' } }))

  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })

  await ui.press({ key: 'refresh' })
  expect(await ui.find({ type: 'Text', text: 'TrumanBox refused the agent token.' })).toBeDefined()
  await ui.unmount()
})

test('the pane opens by itself the first time a box is used, and only then', { options: { token: 'secret' } }, async ($, on) => {
  let opens = 0

  mock.clock(on)
  on('tool.call', () => ({ result: 'ok' }))
  on('session.surfaces', () => ({ value: ['terminal'] }))
  on('ui.open', () => {
    opens += 1

    return { value: { isPlaced: true } }
  })
  on('http.fetch', () => ({ value: { status: 200, ok: true, headers: {}, text: STATE } }))

  await $.tool.call({ tool: 'Bash', command: 'ls' })
  expect(opens).toBe(0)
  await $.tool.call({ tool: 'mcp__trumanbox__browser_navigate', box: 'work', url: 'https://example.com' })
  await $.tool.call({ tool: 'mcp__trumanbox__browser_snapshot', box: 'work' })
  expect(opens).toBe(1)

  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })

  await ui.press({ key: 'refresh' })
  expect(await ui.find({ type: 'Text', text: /this conversation: browser_snapshot/ })).toBeDefined()
  await ui.unmount()
})

test('in a run that draws nowhere, /trumanbox answers in words', { options: { token: 'secret' } }, async ($, on) => {
  mock.clock(on)
  on('session.surfaces', () => ({ value: [] }))
  on('http.fetch', () => ({ value: { status: 200, ok: true, headers: {}, text: STATE } }))

  const answer = await $.command.run(RUN)

  expect(answer.text).toMatch(/work: ready, 1 session/)
})
