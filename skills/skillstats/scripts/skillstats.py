#!/usr/bin/env python3
"""skillstats: which Claude Code skills you actually use, and which never fire.

Reads your local Claude Code transcripts (~/.claude/projects/**/*.jsonl),
counts every time a skill was used, and compares that with what is installed.
Nothing leaves your machine. Standard library only.

A skill counts as "used" when:
  - Claude called the Skill tool with it        (source: auto)
  - you typed it as a slash command, /name      (source: slash)
  - Claude read its SKILL.md file directly       (source: read)
"""
import argparse
import json
import os
import re
import shlex
import sys
import webbrowser
from html import escape
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

HOME = Path.home()
CLAUDE = Path(os.environ.get("CLAUDE_CONFIG_DIR", HOME / ".claude"))

# Built-in slash commands that are not skills.
BUILTIN_COMMANDS = {
    "model", "compact", "clear", "advisor", "autocompact", "config", "help",
    "mcp", "permissions", "hooks", "login", "logout", "status", "cost",
    "resume", "memory", "agents", "doctor", "exit", "context", "usage",
    "plugin", "plugins", "add-dir", "ide", "theme", "vim", "export", "fast",
    "rewind", "review", "bug", "init", "terminal-setup", "statusline",
}

TS_RE = re.compile(r'"timestamp"\s*:\s*"([^"]+)"')
COMMAND_RE = re.compile(r"<command-name>/?([A-Za-z0-9:_.-]+)</command-name>")


# ---------------------------------------------------------------- installed

def _skill_dirs(root):
    """Yield (name, entry) for each <root>/<name>/SKILL.md."""
    if not root.is_dir():
        return
    for d in sorted(root.iterdir()):
        skill_md = d / "SKILL.md"
        if skill_md.is_file():
            try:
                mtime = datetime.fromtimestamp(skill_md.stat().st_mtime, timezone.utc)
            except OSError:
                mtime = None
            # "path" is where the folder sits (used in commands, so a symlink
            # is moved, never its target); "dir" is resolved, for matching reads.
            yield d.name, {"dir": d.resolve(), "path": d, "mtime": mtime}


def installed_skills(project_dirs):
    """Return {skill_name: {"scope", "dir", "path", "mtime", "plugin_id"}}."""
    found = {}
    for name, e in _skill_dirs(CLAUDE / "skills"):
        found[name] = dict(e, scope="user", plugin_id=None)
    for proj in project_dirs:
        for name, e in _skill_dirs(Path(proj) / ".claude" / "skills"):
            found.setdefault(name, dict(e, scope=f"project:{Path(proj).name}", plugin_id=None))

    manifest = CLAUDE / "plugins" / "installed_plugins.json"
    try:
        plugins = json.loads(manifest.read_text(encoding="utf-8")).get("plugins", {})
    except (OSError, ValueError):
        plugins = {}
    for key, installs in plugins.items():
        plugin = key.split("@", 1)[0]
        for inst in installs or []:
            path = inst.get("installPath")
            if not path:
                continue
            for name, e in _skill_dirs(Path(path) / "skills"):
                found.setdefault(f"{plugin}:{name}",
                                 dict(e, scope=f"plugin:{plugin}", plugin_id=key))
    return found


# ---------------------------------------------------------------- usage

def _parse_ts(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _iter_tool_uses(content):
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                yield block


def _user_texts(content):
    """Text the user typed: string content or top-level text blocks, never tool results."""
    if isinstance(content, str):
        yield content
    elif isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                yield str(block.get("text", ""))


def scan(projects_root, skill_dir_index, since):
    """Return (usage, weekly, files).

    usage:     {skill: {"count", "auto", "slash", "read", "last", "sessions"}}
    ever_used: every skill used at any time, ignoring `since`
    weekly: {monday_date: uses that week}
    files:  number of transcript files read
    """
    weekly = defaultdict(int)
    ever_used = set()
    oldest = [None]
    files = 0
    usage = defaultdict(lambda: {"count": 0, "auto": 0, "slash": 0, "read": 0,
                                 "last": None, "sessions": set()})
    # Forked and resumed sessions copy earlier history into new files,
    # so the same event can appear several times. Count each once.
    seen = set()

    def hit(name, source, ts, session, event_id):
        if event_id in seen:
            return
        seen.add(event_id)
        ever_used.add(name)
        if since and (ts is None or ts < since):
            return
        u = usage[name]
        u["count"] += 1
        u[source] += 1
        u["sessions"].add(session)
        if ts and (u["last"] is None or ts > u["last"]):
            u["last"] = ts
        if ts:
            day = ts.astimezone().date()
            weekly[day - timedelta(days=day.weekday())] += 1

    for path in projects_root.rglob("*.jsonl"):
        try:
            fh = path.open(encoding="utf-8", errors="replace")
        except OSError:
            continue
        files += 1
        with fh:
            for lineno, line in enumerate(fh):
                if lineno < 5:
                    m = TS_RE.search(line)
                    t = _parse_ts(m.group(1)) if m else None
                    if t and (oldest[0] is None or t < oldest[0]):
                        oldest[0] = t
                # Cheap prefilter: most lines in a 1 GB+ history are irrelevant.
                if '"Skill"' not in line and "command-name" not in line and "SKILL.md" not in line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(rec, dict):
                    continue
                ts = _parse_ts(rec.get("timestamp"))
                session = rec.get("sessionId") or path.stem
                msg = rec.get("message") or {}
                content = msg.get("content") if isinstance(msg, dict) else None

                rec_id = rec.get("uuid") or f"{rec.get('timestamp')}|{session}"

                for i, tu in enumerate(_iter_tool_uses(content)):
                    inp = tu.get("input") or {}
                    if not isinstance(inp, dict):
                        continue
                    event_id = tu.get("id") or f"{rec_id}|{i}"
                    if tu.get("name") == "Skill" and inp.get("skill"):
                        hit(str(inp["skill"]).lstrip("/"), "auto", ts, session, event_id)
                    elif tu.get("name") == "Read":
                        fp = str(inp.get("file_path", ""))
                        if fp.endswith("SKILL.md"):
                            name = skill_dir_index.get(str(Path(fp).parent.resolve()))
                            if name:
                                hit(name, "read", ts, session, event_id)

                # A typed slash command is a user message that starts with the
                # command tags. Tool output and pasted text never count.
                if (rec.get("type") == "user" and "command-name" in line
                        and not rec.get("isMeta") and not rec.get("isCompactSummary")):
                    for j, text in enumerate(_user_texts(content)):
                        if not text.lstrip().startswith(("<command-message>", "<command-name>")):
                            continue
                        m = COMMAND_RE.search(text)
                        if m and m.group(1) not in BUILTIN_COMMANDS:
                            hit(m.group(1), "slash", ts, session, f"{rec_id}|cmd{j}")
    return usage, weekly, files, ever_used, oldest[0]


# ---------------------------------------------------------------- cleanup

RECENT_DAYS = 14
WINDOWS = os.name == "nt"


def _shell_path(path):
    """A path written for the user's shell, with ~ or $HOME where it helps."""
    path = Path(path)
    try:
        rel = path.relative_to(HOME)
    except ValueError:
        rel = None
    if WINDOWS:
        # Single quotes: PowerShell expands nothing inside them. ' is doubled.
        if rel is not None:
            q = str(rel).replace("'", "''")
            return f"(Join-Path $HOME '{q}')"
        q = str(path).replace("'", "''")
        return f"'{q}'"
    if rel is not None:
        return "~/" + shlex.quote(rel.as_posix())
    return shlex.quote(str(path))


def _move_cmd(sources, dest_dir, make_dest):
    dest = _shell_path(dest_dir)
    srcs = [_shell_path(s) for s in sources]
    if WINDOWS:
        mk = f"New-Item -ItemType Directory -Force -Path {dest} | Out-Null; " if make_dest else ""
        return f"{mk}Move-Item -LiteralPath {', '.join(srcs)} -Destination {dest}"
    mk = f"mkdir -p {dest} && " if make_dest else ""
    return f"{mk}mv {' '.join(srcs)} {dest}/"


def cleanup_plan(installed, ever_used, now, history_start=None):
    """Undoable commands for skills that have never run, at any time.

    "Never" means never in the transcripts that still exist: Claude Code
    deletes old ones (30 days by default), so history_start is reported too.
    Left out: skills added or changed in the last RECENT_DAYS days (no chance
    to run yet) and project skills (shared with other people).
    """
    recent_cut = now - timedelta(days=RECENT_DAYS)
    skills, recent, plugins, project = [], [], [], []
    stamp = now.astimezone().strftime("%Y-%m-%d")
    by_plugin = defaultdict(list)
    for name, e in sorted(installed.items()):
        if e["plugin_id"]:
            by_plugin[e["plugin_id"]].append(name)
            continue
        if name in ever_used:
            continue
        if e["mtime"] and e["mtime"] > recent_cut:
            recent.append(name)
            continue
        if e["scope"] != "user":
            # Project skills live in a shared repo; moving them changes it for
            # everyone, and other people may use them. Never automate that.
            project.append(name)
            continue
        root = e["path"].parent
        # A dated folder, so an earlier clean-up can never block this one.
        disabled = root.parent / "skills-disabled" / stamp
        skills.append({
            "skill": name,
            "root": root,
            "disabled": disabled,
            "disable_command": _move_cmd([e["path"]], disabled, True),
            "restore_command": _move_cmd([disabled / e["path"].name], root, False),
        })

    for pid, names in sorted(by_plugin.items()):
        prefix = pid.split("@", 1)[0] + ":"
        if any(n in ever_used for n in names) or any(u.startswith(prefix) for u in ever_used):
            continue
        plugins.append({
            "plugin": pid,
            "skills": names,
            "disable_command": f"claude plugin disable {pid}",
            "uninstall_command": f"claude plugin uninstall {pid}",
        })

    # One command for everything, grouped by skills folder.
    groups = defaultdict(list)
    for sk in skills:
        groups[(sk["root"], sk["disabled"])].append(sk)
    joiner = "; " if WINDOWS else " && "
    bulk = joiner.join(_move_cmd([installed[s["skill"]]["path"] for s in g], dis, True)
                       for (root, dis), g in groups.items())
    undo = joiner.join(_move_cmd([dis / installed[s["skill"]]["path"].name for s in g], root, False)
                       for (root, dis), g in groups.items())
    prompt = ""
    if skills:
        shell = "PowerShell" if WINDOWS else "shell"
        prompt = (f"Run this {shell} command. It moves my unused Claude Code skills into a "
                  f"dated skills-disabled folder so I can restore them later. Then tell me "
                  f"what moved: {bulk}")
    return {"skills": skills, "recent": recent, "project": project, "plugins": plugins,
            "history_start": history_start.isoformat() if history_start else None,
            "bulk_command": bulk, "undo_command": undo, "claude_prompt": prompt}


# ---------------------------------------------------------------- output

def _ago(ts, now):
    if not ts:
        return "-"
    days = (now - ts).days
    return "today" if days == 0 else f"{days}d ago"


def _day(ts):
    return f"{ts.astimezone().day} {ts.astimezone().strftime('%b %Y')}" if ts else "the start"


def _plural(n, word):
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _ago_words(ts, now):
    if not ts:
        return "unknown"
    days = (now - ts).days
    if days == 0:
        return "today"
    if days == 1:
        return "yesterday"
    return f"{days} days ago"


REPORT_CSS = """
:root {
  color-scheme: light dark;
  --surface: oklch(0.985 0.004 180);
  --text: oklch(0.24 0.012 180);
  --muted: oklch(0.46 0.012 180);
  --border: oklch(0.89 0.008 180);
  --row-hover: oklch(0.96 0.008 180);
  --track: oklch(0.93 0.01 180);
  --accent: oklch(0.5 0.09 185);
  --on-accent: oklch(0.99 0.004 180);
  --accent-link: oklch(0.45 0.09 185);
  --accent-hover: oklch(0.44 0.09 185);
  --code-bg: oklch(0.955 0.008 180);
  --ease-out: cubic-bezier(0.23, 1, 0.32, 1);
  --font: system-ui, -apple-system, "Segoe UI", sans-serif;
  --mono: ui-monospace, "SF Mono", Menlo, Consolas, monospace;
}
@media (prefers-color-scheme: dark) {
  :root {
    --surface: oklch(0.19 0.01 180);
    --text: oklch(0.93 0.006 180);
    --muted: oklch(0.74 0.012 180);
    --border: oklch(0.32 0.012 180);
    --row-hover: oklch(0.23 0.012 180);
    --track: oklch(0.27 0.012 180);
    --accent: oklch(0.74 0.1 185);
    --on-accent: oklch(0.19 0.01 180);
    --accent-link: oklch(0.8 0.09 185);
    --accent-hover: oklch(0.8 0.1 185);
    --code-bg: oklch(0.23 0.012 180);
  }
}
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; overflow-x: clip; }
a { color: var(--accent-link); text-decoration: underline; text-underline-offset: 3px; text-decoration-thickness: 1px; transition: text-decoration-thickness 150ms var(--ease-out); }
@media (hover: hover) and (pointer: fine) { a:hover { text-decoration-thickness: 2px; } }
a:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; border-radius: 2px; }
body {
  margin: 0; overflow-x: clip; background: var(--surface); color: var(--text);
  font: 400 1rem/1.55 var(--font);
  padding: 48px 24px 64px;
  padding-left: max(24px, env(safe-area-inset-left));
  padding-right: max(24px, env(safe-area-inset-right));
}
main, header, footer { max-width: 960px; margin: 0 auto; }
h1 { font-size: 1.75rem; font-weight: 500; line-height: 1.2; margin: 0 0 8px; text-wrap: balance; }
h2 { font-size: 1.125rem; font-weight: 500; line-height: 1.3; margin: 48px 0 8px; text-wrap: balance; }
p { margin: 0 0 16px; max-width: 68ch; text-wrap: pretty; }
.meta { color: var(--muted); font-size: 0.875rem; margin-bottom: 24px; }
.summary { font-size: 1.125rem; }
.note { color: var(--muted); font-size: 0.875rem; }
table { width: 100%; border-collapse: collapse; font-size: 0.875rem; font-variant-numeric: tabular-nums; }
th { text-align: left; font-weight: 500; color: var(--muted); padding: 8px 12px 8px 0; border-bottom: 1px solid var(--border); white-space: nowrap; }
td { padding: 10px 12px 10px 0; border-bottom: 1px solid var(--border); vertical-align: middle; }
tbody tr:hover { background: var(--row-hover); }
th.num, td.num { text-align: right; }
td.skill { font-family: var(--mono); font-size: 0.8125rem; overflow-wrap: break-word; word-break: normal; min-width: 0; }
td.when { white-space: nowrap; }
.short { display: none; }
td.uses { width: 34%; }
.bar { display: flex; align-items: center; gap: 8px; }
.bar-track { flex: 1; height: 8px; background: var(--track); border-radius: 4px; min-width: 40px; }
.bar-fill { height: 100%; background: var(--accent); border-radius: 4px; }
.bar-num { flex-shrink: 0; min-width: 2.5ch; text-align: right; }
.empty { color: var(--muted); padding: 16px 0; border-top: 1px solid var(--border); border-bottom: 1px solid var(--border); }
.chart { display: flex; align-items: flex-end; gap: 8px; height: 160px; margin-top: 32px; border-bottom: 1px solid var(--border); }
.col { flex: 1; display: flex; justify-content: center; align-items: flex-end; height: 100%; min-width: 0; }
.col-bar { position: relative; width: 100%; max-width: 24px; min-height: 2px; background: var(--accent); border-radius: 2px 2px 0 0; }
.col-bar.zero { background: var(--track); }
.col-num { position: absolute; bottom: 100%; left: 50%; transform: translateX(-50%); padding-bottom: 4px; font-size: 0.75rem; color: var(--muted); font-variant-numeric: tabular-nums; }
.axis { display: flex; gap: 8px; margin-top: 6px; }
.axis span { flex: 1; text-align: center; font-size: 0.75rem; color: var(--muted); white-space: nowrap; min-width: 0; }
footer { margin-top: 64px; color: var(--muted); font-size: 0.875rem; }
.status-note { color: var(--muted); }
td.act { text-align: right; width: 1%; white-space: nowrap; }
.step { margin: 24px 0 0; }
.step h3 { font-size: 1rem; font-weight: 500; margin: 0 0 8px; }
pre {
  margin: 0 0 12px; padding: 12px 16px; background: var(--code-bg); border: 1px solid var(--border);
  border-radius: 6px; font: 400 0.8125rem/1.6 var(--mono);
  white-space: pre-wrap; overflow-wrap: anywhere;
}
details { margin-top: 24px; }
summary { cursor: pointer; font-weight: 500; min-height: 44px; display: flex; align-items: center; }
summary:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; border-radius: 4px; }
.codebox { position: relative; margin: 0 0 12px; }
.codebox pre { margin: 0; padding-right: 56px; }
.copy {
  position: relative; display: inline-flex; align-items: center; justify-content: center;
  width: 36px; height: 36px; padding: 0; border: 0; border-radius: 6px;
  background: transparent; color: var(--muted); cursor: pointer;
  transition: background-color 150ms var(--ease-out), color 150ms var(--ease-out), transform 120ms var(--ease-out);
}
.copy::after { content: ""; position: absolute; inset: -4px; }
.codebox .copy { position: absolute; top: 6px; right: 6px; }
.copy svg { width: 18px; height: 18px; }
.copy .ok { display: none; color: var(--accent); }
.copy.done .ok { display: block; }
.copy.done .cp { display: none; }
@media (hover: hover) and (pointer: fine) {
  .copy:hover { background: var(--row-hover); color: var(--text); }
}
.copy:active { transform: scale(0.94); }
.copy:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.plugin { padding: 16px 0; border-top: 1px solid var(--border); }
.sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
@media (prefers-reduced-motion: reduce) { .copy { transition: background-color 150ms linear, color 150ms linear; } .copy:active { transform: none; } }
@media (max-width: 640px) {
  .hide-narrow { display: none; }
  body { padding-top: 32px; }
  .wide { display: none; }
  td.uses { width: 38%; }
  .bar-track { min-width: 24px; }
  .long { display: none; }
  .short { display: inline; }
  .axis span:nth-child(even) { visibility: hidden; }
  .chart, .axis { gap: 4px; }
}
"""


REPORT_JS = """
(function () {
  var status = document.getElementById("copy-status");
  function fallback(text) {
    var t = document.createElement("textarea");
    t.value = text; t.setAttribute("readonly", ""); t.style.position = "fixed"; t.style.opacity = "0";
    document.body.appendChild(t); t.select();
    var ok = false;
    try { ok = document.execCommand("copy"); } catch (e) {}
    document.body.removeChild(t);
    return ok ? Promise.resolve() : Promise.reject();
  }
  function copy(text) {
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text).catch(function () { return fallback(text); });
    }
    return fallback(text);
  }
  document.addEventListener("click", function (e) {
    var b = e.target.closest("button[data-text], button[data-copy]");
    if (!b) return;
    var text = b.dataset.copy ? document.getElementById(b.dataset.copy).textContent : b.dataset.text;
    var name = b.getAttribute("aria-label");
    copy(text).then(function () {
      b.classList.add("done"); b.setAttribute("aria-label", "Copied");
      status.textContent = "Copied to clipboard";
    }, function () {
      status.textContent = "Copy didn't work. Select the text and copy it.";
    }).then(function () {
      clearTimeout(b._t);
      b._t = setTimeout(function () { b.classList.remove("done"); b.setAttribute("aria-label", name); }, 2000);
    });
  });
})();
"""


COPY_ICONS = ('<svg class="cp" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" '
              'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
              '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h9"/></svg>'
              '<svg class="ok" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
              'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>')


def _copy_button(label, target_id=None, text=None):
    data = f'data-copy="{target_id}"' if target_id else f'data-text="{escape(text, quote=True)}"'
    lab = escape(label, quote=True)
    return f'<button type="button" class="copy" {data} aria-label="{lab}" title="{lab}">{COPY_ICONS}</button>'


def _codebox(box_id, text, label):
    return (f'<div class="codebox"><pre id="{box_id}">{escape(text)}</pre>'
            f'{_copy_button(label, target_id=box_id)}</div>')


def _cleanup_html(plan):
    if not any(plan[k] for k in ("skills", "plugins", "recent", "project")):
        return ""
    out = ['<section aria-labelledby="clean-h"><h2 id="clean-h">Clean up</h2>']
    if plan["skills"]:
        n = len(plan["skills"])
        out.append(f"""<p>This moves {_plural(n, 'unused skill')} into a dated skills-disabled folder next to your skills folder. Nothing is deleted, and the undo command puts them back. To keep one, delete its path from the command before you run it.</p>
<div class="step"><h3>Run in your terminal</h3>
{_codebox("cmd-bulk", plan["bulk_command"], "Copy command")}</div>
<div class="step"><h3>Or paste into Claude</h3>
{_codebox("cmd-prompt", plan["claude_prompt"], "Copy prompt")}</div>
<details><summary>Undo</summary>
{_codebox("cmd-undo", plan["undo_command"], "Copy undo command")}</details>""")
    if plan["project"]:
        out.append(f'<p class="note">Not included: {escape(", ".join(plan["project"]))}. Project skills '
                   f'are shared with others, so ask your team before removing them.</p>')
    if plan["recent"]:
        out.append(f'<p class="note">Left out: {escape(", ".join(plan["recent"]))}. They were added '
                   f'or changed in the last {RECENT_DAYS} days, so they haven\'t had a chance to run yet.</p>')
    for i, pl in enumerate(plan["plugins"]):
        out.append(f"""<div class="plugin"><h3>Plugin {escape(pl['plugin'])}</h3>
<p class="note">None of its skills have ever run. It may still add commands or tools you use, so check before removing it.</p>
{_codebox(f"pl-off-{i}", pl["disable_command"], "Copy turn-off command")}
{_codebox(f"pl-rm-{i}", pl["uninstall_command"], "Copy remove command")}</div>""")
    out.append("</section>")
    return "\n".join(out)


def _week_label(d):
    return f"{d.day} {d.strftime('%b')}"


def _week_columns(counts, peak):
    for c in counts:
        if c:
            h = max(2, round(100 * c / peak))
            yield (f'<div class="col"><div class="col-bar" style="height:{h}%">'
                   f'<span class="col-num">{c}</span></div></div>')
        else:
            yield '<div class="col"><div class="col-bar zero"><span class="col-num">0</span></div></div>'


def render_html(rows, weekly, meta, plan):
    """Build a self-contained HTML report. Every value is escaped."""
    now = meta["now"]
    used = [r for r in rows if r["uses"] and r["installed"]]
    never = sorted((r for r in rows if not r["uses"] and r["installed"]),
                   key=lambda r: (r["disable_command"] is None, r["skill"]))
    gone = [r for r in rows if r["uses"] and not r["installed"]]
    top = max([r["uses"] for r in used] + [1])

    def name(n):
        return escape(n).replace(":", ":<wbr>").replace("-", "-<wbr>")

    def when(r):
        if not r["_last"]:
            return "unknown"
        local = r["_last"].astimezone()
        return (f'<time datetime="{escape(r["_last"].isoformat())}" '
                f'title="{escape(local.strftime("%d %b %Y, %H:%M"))}">'
                f'<span class="long">{escape(_ago_words(r["_last"], now))}</span>'
                f'<span class="short">{escape(_ago(r["_last"], now))}</span></time>')

    parts = []
    if meta["installed"]:
        summary = escape(f"You have {_plural(meta['installed'], 'skill')} installed. "
                         f"Claude used {len(used)} of them, and {len(never)} never ran.")
        if plan["skills"]:
            n = len(plan["skills"])
            summary += (f' <a href="#clean-h">{_plural(n, "skill")} can be cleaned up '
                        f'safely</a>.')
    else:
        summary = escape("No installed skills were found in your skill folders.")

    parts.append(f"""<header>
<h1>Skill usage</h1>
<p class="meta">{escape(meta['window'])}, from {_plural(meta['files'], 'transcript')} going back to {escape(_day(meta['history_start']))}. Generated on {escape(_day(now))}.</p>
<p class="summary">{summary}</p>
</header>
<main>""")

    # Skills in use
    parts.append('<section aria-labelledby="used-h"><h2 id="used-h">Skills you use</h2>')
    if used:
        parts.append("""<p class="note">Auto means Claude chose the skill itself. Typed means you ran it as a slash command. Read means Claude opened its SKILL.md directly.</p>
<table><thead><tr><th scope="col">Skill</th><th scope="col">Uses</th><th scope="col" class="num wide">Auto</th><th scope="col" class="num wide">Typed</th><th scope="col" class="num wide">Read</th><th scope="col" class="num wide">Sessions</th><th scope="col">Last used</th></tr></thead><tbody>""")
        for r in used:
            pct = max(2, round(100 * r["uses"] / top))
            parts.append(
                f'<tr><td class="skill">{name(r["skill"])}</td>'
                f'<td class="uses"><div class="bar"><div class="bar-track" aria-hidden="true">'
                f'<div class="bar-fill" style="width:{pct}%"></div></div>'
                f'<span class="bar-num">{r["uses"]}</span></div></td>'
                f'<td class="num wide">{r["auto"]}</td><td class="num wide">{r["slash"]}</td>'
                f'<td class="num wide">{r["read"]}</td><td class="num wide">{r["sessions"]}</td>'
                f'<td class="when">{when(r)}</td></tr>')
        parts.append("</tbody></table>")
    else:
        parts.append('<p class="empty">No skill has run in this period. Use a skill in Claude Code, then run skillstats again.</p>')
    parts.append("</section>")

    # Never used
    parts.append(f'<section aria-labelledby="never-h"><h2 id="never-h">Never used ({len(never)})</h2>')
    if never:
        parts.append("""<p class="note">Remove the ones you don't need, so Claude has fewer skills to choose from. If you wanted one to run, rewrite its description using the words you type when you ask for that task.</p>
<table><thead><tr><th scope="col">Skill</th><th scope="col" class="hide-narrow">Installed in</th><th scope="col">Status</th><th scope="col" class="act"><span class="sr-only">Command</span></th></tr></thead><tbody>""")
        for r in never:
            if r["disable_command"]:
                status = "Never used"
                act = _copy_button(f"Copy the command that moves {r['skill']} out", text=r["disable_command"])
            else:
                status = r["note"].capitalize() if r["note"] else ""
                act = ""
            parts.append(f'<tr><td class="skill">{name(r["skill"])}</td><td class="hide-narrow">{escape(r["scope"])}</td>'
                         f'<td class="status-note">{escape(status)}</td><td class="act">{act}</td></tr>')
        parts.append("</tbody></table>")
    else:
        parts.append('<p class="empty">Every installed skill has run at least once.</p>')
    parts.append("</section>")

    parts.append(_cleanup_html(plan))

    # Weekly chart, last 12 weeks
    today = now.astimezone().date()
    this_monday = today - timedelta(days=today.weekday())
    weeks = [this_monday - timedelta(weeks=i) for i in range(11, -1, -1)]
    counts = [weekly.get(w, 0) for w in weeks]
    peak = max(counts + [1])
    alt = "; ".join(f"week of {_week_label(w)}: {_plural(c, 'use')}" for w, c in zip(weeks, counts))
    parts.append('<section aria-labelledby="week-h"><h2 id="week-h">Uses per week</h2>')
    if not any(counts):
        parts.append('<p class="empty">No skill ran in the last 12 weeks.</p></section>')
    else:
        parts.append(f"""<p class="note">All skills together, last 12 weeks. Each label is the Monday the week starts on.</p>
<div class="chart" role="img" aria-label="{escape(alt)}">""")
        parts.extend(_week_columns(counts, peak))
        parts.append('</div><div class="axis" aria-hidden="true">')
        parts.extend(f"<span>{escape(_week_label(w))}</span>" for w in weeks)
        parts.append("</div></section>")

    # Used but not installed
    if gone:
        parts.append(f"""<section aria-labelledby="gone-h"><h2 id="gone-h">Used, but not in your skill folders ({len(gone)})</h2>
<p class="note">These ran in past sessions but aren't in your skill folders. They are built into Claude, were removed, or were loaded from another folder.</p>
<table><thead><tr><th scope="col">Skill</th><th scope="col" class="num">Uses</th><th scope="col">Last used</th></tr></thead><tbody>""")
        for r in gone:
            parts.append(f'<tr><td class="skill">{name(r["skill"])}</td><td class="num">{r["uses"]}</td><td class="when">{when(r)}</td></tr>')
        parts.append("</tbody></table></section>")

    parts.append("""</main>
<div id="copy-status" class="sr-only" role="status" aria-live="polite"></div>
<footer><p>Made with skillstats from your local Claude Code history. Nothing was uploaded.</p></footer>""")

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>Skill usage - skillstats</title>
<style>{REPORT_CSS}</style>
</head>
<body>
{chr(10).join(parts)}
<script>{REPORT_JS}</script>
</body>
</html>
"""


def _project_dirs_from_transcripts(projects_root):
    """Best-effort list of project folders, for finding project-level skills."""
    dirs = set()
    for path in projects_root.glob("*/*.jsonl"):
        try:
            with path.open(encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if '"cwd"' in line:
                        cwd = json.loads(line).get("cwd")
                        if cwd:
                            dirs.add(cwd)
                        break
        except (OSError, ValueError):
            continue
    return [d for d in dirs if Path(d).is_dir()]


def main(argv=None):
    ap = argparse.ArgumentParser(description="Which Claude Code skills you actually use.")
    ap.add_argument("--days", type=int, help="only count the last N days")
    ap.add_argument("--json", action="store_true", help="print JSON instead of a table")
    ap.add_argument("--html", nargs="?", const="skillstats-report.html", metavar="PATH",
                    help="write an HTML report (default: skillstats-report.html)")
    ap.add_argument("--open", action="store_true", help="open the HTML report in your browser")
    ap.add_argument("--projects", type=Path, default=CLAUDE / "projects",
                    help="transcripts folder (default: ~/.claude/projects)")
    args = ap.parse_args(argv)
    if args.open and not args.html:
        args.html = "skillstats-report.html"
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")

    if not args.projects.is_dir():
        sys.exit(f"No transcripts found at {args.projects}")

    now = datetime.now(timezone.utc)
    since = now - timedelta(days=args.days) if args.days else None

    installed = installed_skills(_project_dirs_from_transcripts(args.projects))
    dir_index = {str(v["dir"]): k for k, v in installed.items()}
    usage, weekly, files, ever_used, history_start = scan(args.projects, dir_index, since)

    rows = []
    for name in sorted(set(installed) | set(usage)):
        u = usage.get(name)
        rows.append({
            "skill": name,
            "installed": name in installed,
            "scope": installed[name]["scope"] if name in installed else "not found",
            "uses": u["count"] if u else 0,
            "auto": u["auto"] if u else 0,
            "slash": u["slash"] if u else 0,
            "read": u["read"] if u else 0,
            "sessions": len(u["sessions"]) if u else 0,
            "last_used": u["last"].isoformat() if u and u["last"] else None,
            "_last": u["last"] if u else None,
        })
    rows.sort(key=lambda r: (-r["uses"], r["skill"]))

    plan = cleanup_plan(installed, ever_used, now, history_start)
    planned = {sk["skill"]: sk for sk in plan["skills"]}
    for r in rows:
        sk = planned.get(r["skill"])
        r["disable_command"] = sk["disable_command"] if sk else None
        r["restore_command"] = sk["restore_command"] if sk else None
        if r["uses"] or not r["installed"]:
            r["note"] = None
        elif sk:
            r["note"] = "never used"
        elif r["skill"] in plan["project"]:
            r["note"] = "in a project"
        elif r["skill"] in plan["recent"]:
            r["note"] = "recently added"
        elif r["skill"] in ever_used:
            r["note"] = "used earlier"
        else:
            r["note"] = "from a plugin"

    meta = {
        "window": f"Last {args.days} days" if args.days else "All time",
        "files": files,
        "installed": len(installed),
        "now": now,
        "history_start": history_start,
    }

    if args.html:
        out = Path(args.html).expanduser().resolve()
        out.write_text(render_html(rows, weekly, meta, plan), encoding="utf-8")
        print(f"Report written to {out}", file=sys.stderr)
        if args.open:
            webbrowser.open(out.as_uri())

    if args.json:
        for r in rows:
            r.pop("_last")
        cleanup = {k: v for k, v in plan.items() if k != "skills"}
        cleanup["skills"] = [{k: v for k, v in sk.items() if k not in ("root", "disabled")}
                             for sk in plan["skills"]]
        print(json.dumps({"skills": rows, "cleanup": cleanup}, indent=2))
        return
    if args.html:
        return

    used = [r for r in rows if r["uses"] and r["installed"]]
    never = [r for r in rows if not r["uses"] and r["installed"]]
    gone = [r for r in rows if r["uses"] and not r["installed"]]
    window = f"last {args.days} days" if args.days else "all time"

    width = max([len(r["skill"]) for r in rows] + [5])
    print(f"\nSkill usage ({window}) - {len(installed)} installed, "
          f"{len(used)} used, {len(never)} never used\n")
    if used:
        print(f"  {'SKILL'.ljust(width)}  USES  AUTO  SLASH  READ  SESSIONS  LAST USED")
        for r in used:
            print(f"  {r['skill'].ljust(width)}  {r['uses']:>4}  {r['auto']:>4}  {r['slash']:>5}"
                  f"  {r['read']:>4}  {r['sessions']:>8}  {_ago(r['_last'], now)}")
    if never:
        print(f"\nNever used ({len(never)}) - your history goes back to {_day(history_start)}:")
        for r in never:
            extra = "" if r["note"] == "never used" else f", {r['note']}"
            print(f"  - {r['skill']}  ({r['scope']}{extra})")
    print_cleanup(plan)
    if gone:
        print(f"\nUsed but not in your skill folders ({len(gone)}) - built-in, removed, "
              f"or loaded from elsewhere:")
        for r in gone:
            print(f"  - {r['skill']}  ({_plural(r['uses'], 'use')}, last {_ago(r['_last'], now)})")
    print()

def print_cleanup(plan):
    if not any(plan[k] for k in ("skills", "plugins", "recent", "project")):
        return
    if plan["skills"]:
        n = len(plan["skills"])
        print(f"\nClean up {_plural(n, 'unused skill')}. They move to a dated skills-disabled "
              f"folder, so you can undo it.")
        print(f"\n  Run in your terminal:\n    {plan['bulk_command']}")
        print(f"\n  Or paste into Claude:\n    {plan['claude_prompt']}")
        print(f"\n  Undo:\n    {plan['undo_command']}")
        print("\n  Want to keep one? Delete its path from the command before you run it.")
    if plan["project"]:
        print(f"\nNot included, because project skills are shared with others: "
              f"{', '.join(plan['project'])}. Ask your team before removing them.")
    if plan["recent"]:
        print(f"\nLeft out: {', '.join(plan['recent'])}. They were added or changed in the "
              f"last {RECENT_DAYS} days, so they haven't had a chance to run yet.")
    for pl in plan["plugins"]:
        print(f"\nPlugin {pl['plugin']}: none of its skills have ever run. "
              f"It may still add commands or tools you use.")
        print(f"    Turn off:  {pl['disable_command']}")
        print(f"    Remove:    {pl['uninstall_command']}")


if __name__ == "__main__":
    main()
