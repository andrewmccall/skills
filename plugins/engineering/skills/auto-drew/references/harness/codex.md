# Auto Drew in Codex

Read once per session; map each generic name in `auto-drew` with these tables.
Drop a field the tool schema rejects and say so.

## Tools

| Generic | Codex |
| --- | --- |
| Subagent tool | `spawn_agent` (`task_name`, optional `model`); `wait` blocks until spawned agents finish. |
| Question tool | Treat as absent in `codex exec`: follow `references/worker.md`. |
| Skill tool | No skill tool: a listed skill's name and file path are in context, and `$name` in a prompt invokes it. Its description is not, unless the run passes `--disable omit_skill_descriptions` (seen in the request `codex exec` 0.177.1 sent, December 2026). Read a routed skill at `../<name>/SKILL.md`. |

## Subagent fields

| Generic | Codex |
| --- | --- |
| Worker agent | `agent_type: "auto-drew-worker"` where setup wrote `$CODEX_HOME/agents/auto-drew-worker.toml` (`~/.codex/agents/`). The parameter appears only when a custom agent exists. Its instructions read `SKILL.md` and `worker.md`; Codex agents cannot preload skills. Otherwise omit `agent_type`. |
| Read-only agent | `agent_type: "explorer"` when listed; otherwise say "do not edit files" and check `git status` after. |
| Model | Omit to inherit. Pass `model` only with a name the tool lists. |

## Paths

| Generic | Codex |
| --- | --- |
| User skills | `~/.agents/skills/<name>/` (`~/.codex/skills/` holds only `.system`) |
| Project skills | `.agents/skills/<name>/` in any folder from the working directory up to the repository root |
| Custom agents | `$CODEX_HOME/agents/*.toml` (verified); `.codex/agents/*.toml` is documented but was not loaded by `codex exec` in probes |
| Explicit-only mark | `agents/openai.yaml` with `policy.allow_implicit_invocation: false`. `disable-model-invocation` is ignored. |
| Saved session | `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl` (format `rollout`); `codex exec --json` output (format `exec`). |
| Host marker in shells | `CODEX_THREAD_ID`, `CODEX_HOME`. `CLAUDECODE` may be inherited from a parent Claude Code. |
