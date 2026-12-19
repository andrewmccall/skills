# Auto Drew in GitHub Copilot CLI

Read once per session; map each generic name in `auto-drew` with these tables.
Drop a field the tool schema rejects and say so.

## Tools

| Generic | Copilot CLI |
| --- | --- |
| Subagent tool | `task`; `agent_type` selects the agent, `prompt` carries the kickoff. It runs the agent and returns its reply. |
| Question tool | `ask_user`. Absent with `--no-ask-user`: follow `references/worker.md`. |
| Skill tool | Skills marked `disable-model-invocation: true` are hidden from you; `/name` in a prompt invokes one. Read a routed skill at `../<name>/SKILL.md`. |

## Subagent fields

| Generic | Copilot CLI |
| --- | --- |
| Worker agent | `agent_type: "auto-drew-worker"` where setup wrote `~/.copilot/agents/auto-drew-worker.agent.md` or `.github/agents/auto-drew-worker.agent.md`; its `skills:` list preloads `auto-drew`. Otherwise `"general-purpose"`. |
| Read-only agent | `"explore"`; say "do not edit files" and check `git status` after. |
| Model | Omit: the agent inherits the session model. |

## Paths

| Generic | Copilot CLI |
| --- | --- |
| User skills | `~/.copilot/skills/<name>/` or `~/.agents/skills/<name>/` |
| Project skills | `.github/skills/`, `.agents/skills/` or `.claude/skills/` |
| Custom agents | `~/.copilot/agents/*.agent.md` (`$COPILOT_HOME/agents`), `.github/agents/*.agent.md` |
| Explicit-only mark | `disable-model-invocation: true` in `SKILL.md` frontmatter. `agents/openai.yaml` is ignored. |
| Saved session | `~/.copilot/session-state/<id>/events.jsonl`. `task.py` and `session.py` read it with `--format copilot`: a compatibility reader for the shape Copilot CLI 1.0.125 wrote in December 2026, not yet run with a hosted model. |
| Host marker in shells | `COPILOT_CLI`. `CLAUDECODE` may be inherited from a parent Claude Code. |
