# skillstats

**See which Claude Code skills you actually use, and which never fire.**

You installed 20 skills. Claude uses 5 of them. The rest sit there, adding to the skill list Claude reads every session, and some of them never trigger because their description doesn't match how you ask for things.

`skillstats` reads your local Claude Code history and tells you which is which. Then Claude helps you delete the dead ones or fix their descriptions. Nothing leaves your machine.

![skillstats report](docs/report.png)

## Use it inside Claude Code

Install the plugin (Claude Code 2.1.275 or later):

```text
/plugin install skillstats --marketplace nsijwali/skillstats
```

On older versions, run these two commands instead:

```text
/plugin marketplace add nsijwali/skillstats
/plugin install skillstats@skillstats
```

Then type:

```text
/skillstats
```

Claude will:
1. Read your history and open the report in your browser.
2. Tell you your top skills, the ones that never ran, and any two skills that do the same job.
3. Read the description of each unused skill, and either suggest removing it or suggest a rewritten description that will trigger.
4. Change or delete a skill only after you say yes to that specific skill.

To look at a shorter period, add a number of days: `/skillstats 30`.

## Use it from the terminal

The script runs on its own. You need Python 3.9 or newer, and there are no dependencies.

```bash
curl -O https://raw.githubusercontent.com/nsijwali/skillstats/main/skills/skillstats/scripts/skillstats.py
```

```bash
python3 skillstats.py
```

```text
Skill usage (all time) - 18 installed, 9 used, 9 never used

  SKILL                   USES  AUTO  SLASH  READ  SESSIONS  LAST USED
  hyperframes-director      12    12      0     0        12  3d ago
  watching-videos           10    10      0     0        10  4d ago
  last30days:last30days      6     3      3     0         6  2d ago
  humanizer                  3     3      0     0         3  2d ago

Never used (3):
  - li-comment  (user)
  - li-reply  (user)
  - media-use  (user, recently added)

Clean up 2 unused skills. They move to a skills-disabled folder, so you can undo it.

  Run in your terminal:
    mkdir -p ~/.claude/skills-disabled && mv ~/.claude/skills/li-comment ~/.claude/skills/li-reply ~/.claude/skills-disabled/

  Or paste into Claude:
    Move these Claude Code skills, which I never use, out of my skills folder into a skills-disabled folder next to it, so I can restore them later: li-comment, li-reply.

  Undo:
    mv ~/.claude/skills-disabled/li-comment ~/.claude/skills-disabled/li-reply ~/.claude/skills/
```

## Clean up in one step

For skills that have never run, skillstats writes the commands for you:

- **A terminal command** that moves them all to a `skills-disabled` folder next to your skills folder. Nothing is deleted.
- **A prompt to paste into Claude**, if you'd rather have Claude do it.
- **An undo command** that puts them back.
- **For a plugin whose skills never ran:** `claude plugin disable` and `claude plugin uninstall` commands. The plugin may still add commands or tools you use, so check before removing it.

In the HTML report, each command has a copy icon, and so does each unused skill.

To keep the suggestions safe, it leaves some skills out:
- Skills added or changed in the last 14 days. They haven't had a chance to run yet.
- With `--days`, skills that ran before that period. Only skills that have never run get a command.

On Windows the commands are written for PowerShell.

Options:

| Flag | What it does |
|---|---|
| `--open` | Writes the HTML report and opens it in your browser |
| `--html [PATH]` | Writes the HTML report to a file (default: `skillstats-report.html`) |
| `--days N` | Only counts the last N days |
| `--json` | Prints the results as JSON |

The HTML report is a single file with no external requests. It follows your system's light or dark mode and works on a phone screen.

## What counts as a use

| Column | Meaning |
|---|---|
| Auto | Claude chose the skill on its own |
| Typed (SLASH) | You typed it, like `/humanizer` |
| Read | Claude opened the skill's `SKILL.md` file directly |
| Sessions | How many separate sessions used it |

When you fork or resume a session, Claude Code copies the earlier history into a new file. `skillstats` counts each event only once, so those copies don't inflate the numbers. Text that only appears in tool output or pasted content isn't counted either.

## What to do with the results

- **Never used, and you don't need it:** delete it. A shorter skill list means Claude has less to choose from and picks better.
- **Never used, but you wanted it to fire:** its `description` doesn't match how you phrase requests. Rewrite it using the words you actually type.
- **High Typed count with low Auto count:** Claude doesn't recognise when to use it on its own. Improve the description.

## Where it looks

- Transcripts: `~/.claude/projects/**/*.jsonl`, including subagent transcripts. If you set `CLAUDE_CONFIG_DIR`, it looks there.
- Installed skills: `~/.claude/skills/`, each project's `.claude/skills/`, and the skills inside installed plugins.

The script only reads files. It never changes or uploads anything.

## License

MIT
