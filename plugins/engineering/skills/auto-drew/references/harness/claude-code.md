# Auto Drew in Claude Code

Read once per session; map each generic name in `auto-drew` with these tables.
Drop a field the tool schema rejects and say so.

## Tools

| Generic | Claude Code |
| --- | --- |
| Subagent tool | `Agent`; `subagent_type` selects the agent. It notifies you when the agent finishes; wait for that, never poll. |
| Question tool | `AskUserQuestion`. Absent in `claude -p` and in subagents: follow `references/worker.md` instead. |
| Skill tool | `Skill`. It refuses and hides skills marked `disable-model-invocation: true`, so read a routed skill at `../<name>/SKILL.md`. |

## Subagent fields

| Generic | Claude Code |
| --- | --- |
| Worker agent | `subagent_type: "auto-drew-worker"` where setup wrote `~/.claude/agents/auto-drew-worker.md` or `.claude/agents/auto-drew-worker.md`; its `skills:` list preloads `auto-drew`. Otherwise `"general-purpose"`. |
| Read-only agent | `"Explore"`. It keeps `Bash`, so say "do not edit files" and check `git status` after. |
| Isolated checkout | `isolation: "worktree"`; name the branch the worker starts from. |
| Model | Omit to inherit. `model` takes `opus`, `sonnet`, `haiku` or `fable`; `effort` sets the reasoning level. |

## Paths

| Generic | Claude Code |
| --- | --- |
| User skills | `~/.claude/skills/<name>/` |
| Project skills | `.claude/skills/<name>/` |
| Custom agents | `~/.claude/agents/*.md`, `.claude/agents/*.md` |
| Explicit-only mark | `disable-model-invocation: true` in `SKILL.md` frontmatter. `agents/openai.yaml` is ignored. |
| Saved session | `~/.claude/projects/<slug>/<session-id>.jsonl`; subagents in `<session-id>/subagents/`. `task.py`/`session.py` format `claude`. |
| Host marker in shells | `CLAUDECODE=1`, inherited by any CLI started from here. |
