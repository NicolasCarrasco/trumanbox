// Runs the pane's own parsing against a live TrumanBox, outside Claude Code:
//
//   TRUMANBOX_TOKEN=... node --experimental-strip-types tests/live-check.mjs [http://localhost:6900]
//
// Needs an official Node build, 22.6 or later (it imports the TypeScript file
// as it is; some distribution builds leave that support out, and from
// Node 23.6 the flag is not needed).
import {
  baseUrl,
  byteLength,
  parseState,
  pngSize,
  rdpAddress,
  screenshotUrl,
  stateUrl,
  thumbCells,
  toBase64,
  viewerUrl,
} from '../hooks/bay.ts'

const base = baseUrl(process.argv[2] ?? process.env.TRUMANBOX_URL ?? '')
const headers = { authorization: `Bearer ${process.env.TRUMANBOX_TOKEN ?? ''}` }
const answer = await fetch(stateUrl(base), { headers })

if (!answer.ok) {
  console.error(`GET /api/state: HTTP ${answer.status}`)
  process.exit(1)
}
const bay = parseState(await answer.text())
let failures = 0

console.log(`TrumanBox ${bay.version || '?'} at ${base}: ${bay.boxes.length} box(s)`)

for (const box of bay.boxes) {
  const shot = await fetch(screenshotUrl(base, box.name, 320), { headers })
  const png = toBase64(new Uint8Array(await shot.arrayBuffer()))
  const size = shot.ok ? pngSize(png) : null

  if (size === null && box.state !== 'down') failures += 1
  console.log(
    [
      `- ${box.name} [${box.state}: ${box.statusText}]`,
      `sessions=${box.sessions.length}`,
      `focus=${box.focus ?? '-'}`,
      `rdp=${rdpAddress(base, box) ?? '-'}`,
      `viewer=${viewerUrl(base, box.name, true)}`,
      size === null
        ? `thumbnail: none (HTTP ${shot.status})`
        : `thumbnail: ${size.width}x${size.height}px, ${byteLength(png)} bytes, ${JSON.stringify(thumbCells(size, 42))} cells`,
    ].join('  '),
  )
}
process.exit(failures === 0 ? 0 : 1)
