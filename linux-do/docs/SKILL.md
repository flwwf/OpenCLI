# Read linux.do with the ldo CLI

> This CLI is the `linux-do` member of the OpenCLI collection (local repo `~/workspace/opencli/`, GitHub `flwwf/OpenCLI`). Each member CLI lives in its own top-level directory of that repo; this one is `~/workspace/opencli/linux-do/`.

## Run the CLI

- Run the CLI at `~/workspace/opencli/linux-do/ldo.py` with `python3` when the user wants linux.do content read from this machine or another server. It is a single file with no required third party dependencies; the only optional one is curl_cffi, used solely by the `--impersonate` flag described below.

- List the newest topics with `python3 ~/workspace/opencli/linux-do/ldo.py latest --limit 30`. Add `--page 1` for the next page.

- Read one topic and its first posts with `python3 ~/workspace/opencli/linux-do/ldo.py topic <topic_id> --posts 20`. The JSON output reports how many posts the full thread holds, so say when only the first page came back.

- Search posts with `python3 ~/workspace/opencli/linux-do/ldo.py search "<keywords>"` and list the forum structure with `python3 ~/workspace/opencli/linux-do/ldo.py categories`.

- Consume the default JSON output in scripts. Add `--human` for a person reading in the terminal and `--raw` when the caller needs the untouched Discourse response.

- Read `~/workspace/opencli/linux-do/README.md` and `~/workspace/opencli/linux-do/docs/fluxdo-notes.md` before changing the CLI. The notes record how the fluxdo client talks to linux.do and why the CLI is shaped the way it is.

## Authenticate with a cookie only when needed

- Run anonymously first for public content. Pass a cookie only when the target content needs a login.

- Take the cookie from the `--cookie-file` flag, the `LINUXDO_COOKIE_FILE` or `LINUXDO_COOKIE` environment variables, or the default file at `~/.config/linux-do/cookie.txt`. Accept a raw Cookie header string, one key and value per line, or a Netscape cookies.txt export.

- Keep the cookie file at permission 600 and outside any git repository. Never write a cookie value into code, a skill, a report or chat output.

- Verify a new cookie with `python3 ~/workspace/opencli/linux-do/ldo.py whoami` before relying on it. It prints the logged in username and trust level, or fails with exit code 5 when the cookie is dead.

- Never ask the user for their linux.do password. Login on linux.do needs a web page and a captcha, so the cookie always comes from the user's own browser export.

## Read the cookie straight from the user's browser on their Mac

- When the CLI runs on the user's own Mac, skip the manual export: `python3 ~/workspace/opencli/linux-do/ldo.py --from-browser <browser> <command>` extracts the linux.do cookies from that browser's local profile store. Supported names: `ego`, `chrome`, `edge`, `brave`, `chromium`, `arc`, `firefox`, plus `auto`. Safari is deliberately unsupported (binary cookie store plus a Full Disk Access requirement); say so instead of trying.

- The user's main browser is Ego Lite, so prefer `--from-browser ego`; `auto` tries ego first, then chrome, edge, brave, chromium, arc, firefox. Ego's data lives at `~/Library/Application Support/Citro Labs/ego lite/` with one `<profileId>/` directory per profile, and its Keychain item is the lowercase service `ego safe storage` (account `ego`).

- Only the one named browser is ever read; cookies are never merged across browsers. Within that browser every profile is scanned and the one actually holding a `_t` cookie wins; if several profiles hold `_t`, the CLI probes each with whoami and prefers the one that passes. It reports the chosen browser and profile on stderr and never prints cookie values.

- Add `--save-cookie` to persist an extracted cookie to `~/.config/linux-do/cookie.txt` at permission 600, so later runs (including on a server, if the file is copied over) can reuse it without the browser.

- Chromium-family cookies are encrypted; on first use macOS shows a Keychain access prompt for the browser's Safe Storage password and the user must click Allow. This only works on macOS — on Linux or a server the CLI fails with an explicit message, so use `--cookie-file` there instead. The Mac flow was verified on the user's machine on 2026-12-04: `--from-browser ego whoami` read the Ego Lite / Default cookies (including `_t`) with keychain decryption working, but the request was still Cloudflare challenged; aligning cf_clearance, UA and fingerprint (below) is the pending retest.

- After a successful `--from-browser` extraction the CLI prints the names (never the values) of the cookies it is about to send on stderr. Check that list first when a request is challenged: if `cf_clearance` is missing, that profile has not passed a Cloudflare challenge in that browser yet — have the user open linux.do in that browser once so it gets issued, then rerun.

- Treat exit code 3 as a Cloudflare challenge, not as an outage. A plain script client has no browser TLS fingerprint, so anonymous reads from a server IP can be challenged even for public pages.

- Remember that the `cf_clearance` cookie is bound to the export IP and user agent. A cookie exported on the user's computer may fail on a server with a different IP, and the fix is a fresh export from a browser on that network, not a retry loop. The UA half of the binding is fixable on the same machine: `--user-agent "<UA>"` overrides the CLI's default UA — get the browser's real UA by running `navigator.userAgent` in that browser's devtools console and pass it verbatim.

- Optional `--impersonate`: when the user has installed the optional curl_cffi dependency (`python3 -m pip install curl_cffi`), requests go through curl_cffi with a Chrome TLS fingerprint, so a script client running on the user's own machine presents the same fingerprint as their browser while reusing their own login state. It is off by default, the zero-dependency stdlib path is unchanged, and without curl_cffi the CLI exits with code 2 plus the install command instead of silently falling back. With `--impersonate` and no explicit `--user-agent`, the CLI sends no UA of its own so the fingerprint's UA applies; pair it with `--user-agent` when the cf_clearance was issued to a specific browser UA.

- Treat exit code 4 as rate limiting. Slow down and respect the wait instead of hammering the forum.

- Do not build challenge solving around this CLI: `--impersonate` only aligns the local client's fingerprint with the user's own browser so their own login state works; it does not solve challenges. When the script path is blocked, fall back to reading through the browser and say plainly which path produced the data.

## Fit with the LINUX DO deal watch

- Read `~/workspace/goals/linux-do/GOAL.md` before using this CLI for the deal watch. That goal already tracks new topics through RSS summaries and a seen ids file, and its cron jobs depend on that path.

- Offer the CLI as a structured upgrade for the watch, with category ids, tags, counts and full post text that RSS summaries lack. Switch a cron job to it only after a cookie backed run against the real site has been verified, and keep the RSS path as the fallback.

- Keep the watch judgement rules unchanged. The CLI only fetches data, and filtering real deals from ads stays with the goal workflow that consumes the output.

## Available connectors

- Use `muse.connector_search` to find other connectors and `muse.skill_search` to find related skills.

- If nothing here fits, look on the web for a maintained API or MCP server and set it up with [Custom Connectors and MCPs](/opt/muse/skills/custom-connector-setup/SKILL.md), or build a custom connector.

## Websites

- [linux.do](https://linux.do/) for the forum itself. Carry the topic id or search terms into the browser task when the CLI is challenged, and verify the title and latest reply there.

- [fluxdo on GitHub](https://github.com/Lingyan000/fluxdo) for the third party client this CLI is modeled on. Check its discourse service sources when an endpoint or header question comes up.
