# Read linux.do with the ldo CLI

> This CLI is the `linux-do` member of the OpenCLI collection (local repo `~/workspace/opencli/`, GitHub `flwwf/OpenCLI`). Each member CLI lives in its own top-level directory of that repo; this one is `~/workspace/opencli/linux-do/`.

## Run the CLI

- Run the CLI at `~/workspace/opencli/linux-do/ldo.py` with `python3` when the user wants linux.do content read from this machine or another server. It is a single file with no third party dependencies.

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

- Treat exit code 3 as a Cloudflare challenge, not as an outage. A plain script client has no browser TLS fingerprint, so anonymous reads from a server IP can be challenged even for public pages.

- Remember that the `cf_clearance` cookie is bound to the export IP and user agent. A cookie exported on the user's computer may fail on a server with a different IP, and the fix is a fresh export from a browser on that network, not a retry loop.

- Treat exit code 4 as rate limiting. Slow down and respect the wait instead of hammering the forum.

- Do not build or use challenge solving, fingerprint spoofing or other detection evasion around this CLI. When the script path is blocked, fall back to reading through the browser and say plainly which path produced the data.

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
