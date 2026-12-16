---
name: skillstats
description: Show which Claude Code skills the user actually uses, which never run, and how to fix or remove the unused ones. Use when the user runs /skillstats, or asks "which skills do I use", "which skills never fire", "clean up my skills", "skill usage", or "why doesn't my skill trigger".
argument-hint: "[days]  e.g. /skillstats 30"
allowed-tools: Bash(python3:*), Bash(python:*), Read
user-invocable: true
---

# skillstats

Report which skills the user actually uses, then help them act on it. Everything runs locally and only reads files.

## 1. Run the report

The script is `scripts/skillstats.py` in this skill's base directory. Run it once with both outputs. If the user gave a number of days (for example `/skillstats 30`), add `--days 30`. Otherwise leave `--days` out.

```bash
python3 "<base dir>/scripts/skillstats.py" --json --html "${TMPDIR:-/tmp}/skillstats-report.html" --open
```

On Windows, use `python` and a path under `%TEMP%`.

- The JSON goes to stdout. It has two keys: `skills` (one row per skill) and `cleanup` (ready-made commands). The line `Report written to <path>` goes to stderr. The `--open` flag opens the HTML report in the browser.
- If Python 3.9+ is missing, say so and stop.
- If there are no transcripts, tell the user skillstats needs some Claude Code history to read, and stop.

## 2. Summarise in chat

Keep the summary short:
- One line: how many skills are installed, how many have been used, and how many never ran.
- The top 3 skills, with their use counts.
- Every installed skill with `uses: 0`, with its `note` (never used, recently added, used earlier, or from a plugin).
- Duplicates: two used skills that clearly do the same job. Point them out.
- The path of the HTML report.

## 3. Diagnose the never-used skills

For each installed skill with `uses: 0`, read the `description` in its `SKILL.md`. Look in the folder that matches its `scope`: `~/.claude/skills/<name>/` for `user`, the project's `.claude/skills/` for `project:*`, the plugin's install folder for `plugin:*`.

Sort each one into one of these, with one short reason:
- **Probably not needed.** It overlaps with a skill they do use, or doesn't fit their work.
- **Description too vague to trigger.** Suggest a rewritten `description` line that uses the words a person types when asking for that task.

High `slash` with low `auto` means Claude doesn't recognise when to use the skill on its own. Suggest a better description for these too.

## 4. Give copy-ready commands

The `cleanup` object holds commands that are safe to run and can be undone. It only includes skills that have never run at any time and weren't added or changed in the last 14 days. Show them in this order, each in its own code block:

1. **Run in your terminal:** `cleanup.bulk_command`. It moves the unused skills to a `skills-disabled` folder. If you advised keeping some of them, build the command from their per-skill `disable_command` values instead.
2. **Undo:** `cleanup.undo_command`.
3. **Plugins:** for each entry in `cleanup.plugins`, give `disable_command` (turns it off, can be undone) and `uninstall_command`. Say that the plugin may still add commands or tools they use.

Mention skills in `cleanup.recent` by name. Say they're too new to judge.

Mention skills in `cleanup.project` by name too. They're shared with the user's team, so tell the user to check with the team before removing them, and never move them yourself.

"Never used" means not used since `cleanup.history_start`. Claude Code deletes old transcripts (after 30 days by default), so say that date when you call a skill unused.

Then offer to run the move yourself.

## 5. Act only with permission

Changing or deleting skills is the user's call:
- Never delete a skill or edit a `SKILL.md` unless the user says yes to that specific skill.
- When they agree, run the matching `disable_command` (or `bulk_command`). It moves folders to a `skills-disabled` folder so they can be restored. Renaming a folder inside `skills/` doesn't disable it. Never hard-delete.
- Never run `claude plugin uninstall` for the user. Give them the command to run themselves.
- Never touch skills that come from plugins. Tell the user to uninstall the plugin instead.
