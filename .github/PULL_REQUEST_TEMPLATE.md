## What this changes

<!-- One or two sentences. Link the issue if there is one: Fixes #123 -->

## Why

## How it was tested

<!-- Commands you ran and on what (OS, architecture, client). "Not tested on X" is useful too. -->

- [ ] Browser-free tests pass: `python -m pytest tests/test_api.py tests/test_runtime.py tests/test_windows.py tests/test_mcp_http.py tests/test_cdp_filter.py tests/test_idle.py`
- [ ] Browser or live-container tests, if the change touches what they cover
- [ ] `claude plugin validate ./plugin`, if the change touches `plugin/`

## Checklist

- [ ] One purpose; no unrelated changes
- [ ] `docs/ARCHITECTURE.md` updated in this pull request if an interface changed
- [ ] User docs updated if behaviour changed (`docs/` and, if you can, `docs/es/`)
- [ ] Panel strings added to both `en` and `es` in `trumanbox/web/i18n.js`
- [ ] No tokens, passwords, hostnames, IP addresses or account names in code, tests or screenshots
- [ ] Commits are signed off (`git commit -s`), see CONTRIBUTING.md
