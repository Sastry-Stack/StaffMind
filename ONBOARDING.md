# Team Onboarding — Claude Code usage & cost monitoring

Recommended for everyone using Claude Code: keep an eye on your own token usage
and spend. Two community tools do this. **Both are read‑only** — they only read
the usage logs Claude Code already writes on your own machine. Nothing is sent
anywhere, and no API key is needed.

> These are not Claude Code "plugins" — they're small standalone CLIs. Each
> person installs/runs them locally (there's no org‑wide push). This page is the
> one‑command setup so everyone can add them in a minute.

---

## 1. ccusage — quick usage & cost reports  (nothing to install)

Needs Node.js. `npx` fetches it on demand, so there's nothing to install:

```bash
npx ccusage@latest            # daily cost table (default)
npx ccusage@latest monthly    # monthly totals
npx ccusage@latest session    # per Claude Code session
npx ccusage@latest blocks --live   # live 5-hour-block dashboard
```

Good for: "what did I spend today / this month?" at a glance.

---

## 2. Claude‑Code‑Usage‑Monitor — real‑time monitor  (install once)

A live terminal dashboard: burn rate, plan limits, and "will I hit my cap"
predictions.

```bash
# preferred:
uv tool install claude-monitor
# or:
pipx install claude-monitor
# no uv/pipx? user-level pip works too:
python3 -m pip install --user claude-monitor

# then run (any of these commands work):
claude-monitor        # aliases: cmonitor · ccm · ccmonitor
```

**PATH note (only if the command isn't found after a `--user` pip install):**
add your user bin to PATH —
- macOS: `~/Library/Python/3.x/bin`
- Linux: `~/.local/bin`

Good for: leaving a live meter open while you work.

---

## TL;DR

| Tool | Install | Run | Best for |
|---|---|---|---|
| **ccusage** | none (`npx`) | `npx ccusage@latest` | quick daily/monthly cost |
| **claude‑monitor** | `uv tool install claude-monitor` | `claude-monitor` | live real‑time meter |
