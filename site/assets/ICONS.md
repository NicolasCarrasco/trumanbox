# Icons and logos on the landing page

The landing shows third-party marks as small SVG symbols (the shared sprite `site/assets/icons.svg`, ids
starting with `b-`, used by every page). They are there to say what TrumanBox **works with**, **runs on**
and **is built on**. Nothing is hot-linked: the paths are copied into that file.

All trademarks and logos belong to their respective owners. TrumanBox is an independent open-source project,
not affiliated with or endorsed by them.

## Rules

- Nominative use only: next to the product's name, in a "works with", "runs on" or "built on" context.
- Unmodified shape. Single colour following the page theme (`currentColor`), except Chromium, which keeps its
  own colours.
- Small: never larger or more prominent than TrumanBox's own mark, never combined with it.
- No logo inside the drawn screens of the use cases: those show invented apps only.
- A brand that has no mark in the sources below is shown as text.

## Sources

| Symbol | Mark | Source | Licence of the icon file |
|---|---|---|---|
| `b-linux` | Linux (Tux) | Simple Icons 16.40.0, `linux` | CC0 1.0 |
| `b-apple` | Apple (for macOS) | Simple Icons 16.40.0, `apple` | CC0 1.0 |
| `b-windows` | Windows | Simple Icons 16.40.0, `windows11` | CC0 1.0 |
| `b-docker` | Docker | Simple Icons 16.40.0, `docker` | CC0 1.0 |
| `b-claude` | Claude (for Claude Code) | Simple Icons 16.40.0, `claude` | CC0 1.0 |
| `b-openai` | OpenAI (for Codex CLI and ChatGPT) | Simple Icons 16.40.0, `openai` | CC0 1.0 |
| `b-gemini` | Google Gemini (for Gemini CLI) | Simple Icons 16.40.0, `googlegemini` | CC0 1.0 |
| `b-cursor` | Cursor | Simple Icons 16.40.0, `cursor` | CC0 1.0 |
| `b-vscode` | Visual Studio Code | Simple Icons 16.40.0, `visualstudiocode` | CC0 1.0 |
| `b-opencode` | OpenCode | Simple Icons 16.40.0, `opencode` | CC0 1.0 |
| `b-cline` | Cline | Simple Icons 16.40.0, `cline` | CC0 1.0 |
| `b-playwright` | Playwright (also for Playwright MCP) | Simple Icons 16.40.0, `playwright` | CC0 1.0 |
| `b-chromium` | Chromium | The Chromium source tree, `chrome/app/theme/chromium/product_logo.svg` | BSD-3-Clause (The Chromium Authors) |

Simple Icons: <https://simpleicons.org>, <https://github.com/simple-icons/simple-icons> (the collection is CC0;
the marks themselves remain trademarks of their owners). The Chromium file was copied without its clip path,
which only crops to the canvas.

noVNC, TigerVNC and xrdp are named in text. The other symbols in the sprite (ids starting with `i-`) are
generic pictograms drawn for this page.

## Changing one

Replace the `<path>` inside the `<symbol>` in both HTML files, keep the `viewBox`, and update the table above.
If a brand owner asks for a mark to be removed, replace the `<svg>` uses with plain text.
