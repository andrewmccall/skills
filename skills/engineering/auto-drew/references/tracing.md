# Session evidence and checkpoints

## task.py

```sh
python3 /installed/auto-drew/scripts/task.py \
  --todo /project/.engineering/tasks/fix-queue/TODO.md --task-id fix-queue \
  --project /project --session /absolute/path/to/session.jsonl --format rollout \
  --reason 'Verified retry behaviour; remaining failure case recorded'
```

`--format` is `rollout` (Codex saved session), `exec` (`codex exec --json`),
`claude` (Claude Code transcript) or `copilot` (Copilot CLI event log). Use only a session path the host gave you;
never scan other sessions to guess one. Supply `--from-line` only for a known
task-start line. `--store` overrides the shared root
`~/.agent/auto-drew/<project-id>/<task-id>/`; a Git worktree shares its main
checkout's project id. `--residue --project <checkout> [--todo <TODO>]` instead
lists leftover worktrees, branches, untracked files outside the TODO's folder
and stashes; it removes nothing.

Both modes report the project's store under `store`: its size and the finished
tasks (every TODO box ticked) that no agent-eval score report covers. Nothing
in it expires. At 10 such tasks, or above 500 MB (`--warn-unevaluated`,
`--warn-mb`), they print one note suggesting an agent-eval review; after it,
agent-eval's `store.py cleanup` lists what the review no longer needs, deleted
only once the owner agrees.

Use the host's saved session as the detailed activity record: a Codex rollout or
`codex exec --json` stream, a Claude Code transcript under
`~/.claude/projects/<project-slug>/<session-id>.jsonl`, or a Copilot CLI event
log under `~/.copilot/session-state/<session-id>/events.jsonl`
(`task.py`/`session.py` `--format rollout|exec|claude|copilot`). Keep one active
Markdown TODO per task across its sessions. Multiple tasks can share one session;
never use session ID as task ID or treat the latest/unchecked TODO as active.
At pickup, match the task's goal to the request and verify its claims against the
current checkout. Forgotten TODOs remain separate until their actual work is
resumed or reviewed; an uncleared checkbox is not evidence of current work.
Repository conventions take precedence over the default task-file paths.

Update at the work boundaries specified in `auto-drew`, then use its bundled
`task.py` to retain that version, reason and explicit session link. It writes
`history.jsonl` and content-addressed Markdown versions in
`~/.agent/auto-drew/<project-id>/<task-id>/`, independently of disposable worktrees.
The TODO itself links to this history. Keep the same task ID and history binding
on continuation. Each task history has one writer; separate concurrent tasks
have separate files. This is a small file helper, not an automatic host hook.

Eval's `session.py --history /absolute/task/history.jsonl` loads that task's
retained versions and linked sessions. A known `--from-line` records a task-start
hint; each checkpoint also records the source length then. These are review
pointers, not a guarantee that every event between them belongs to the task.
Review start/end boundaries and interleaved work before judging coverage.

No past TODO versions are invented. Missing links/files or changes after the last
checkpoint leave gaps; copy a saved session into the private store only when a
review needs it. History retains TODO copies, not transcript copies or dirty
code. A checked box without verification evidence establishes neither success
nor reproducibility.

## Review after the work

Extract public messages, tool calls/results and available session metadata after
the task, then annotate actual capability use, outcomes and human decisions.
Reading or mentioning `SKILL.md` is not proof that its workflow ran. Missing calls,
child sessions (Claude Code subagent transcripts in `<session-id>/subagents/`) or
attachments leave coverage unknown; an absent trace does not
prove zero ceremony. Use ordinary updates to explain consequential choices when
they occur, without extra per-invocation logging calls.

Use `agent-eval` for an evaluation request. Its bundled scripts prepare public
evidence, score judged observations and compare paired reports; its guides explain
task boundaries, judgement and conditional improvement work. It is generic: Auto
Drew's catalogue, store and review notes reach it through
[eval/profile.json](../eval/profile.json). Offline extraction and
scoring require no live agent adapter. The evaluator is a specialist capability,
not a runtime hook or an orchestrator.
Keep raw sessions/review packets private by default: tool outputs may contain
sensitive project data. Retain only evidence needed for the review.

## Useful checkpoints

Record an existing Git commit, retained worktree and explicit TODO/artifact paths
when restarting or comparing that point has concrete value. Use ordinary task
state or review artifacts for these references. Historical dirty code must be
preserved at the time if it is needed for restoration; a later diff hash cannot
recover it. Git references do not restore databases, processes or model state.

Rescoring the same judged observations is deterministic replay. Testing another
harness version requires a fresh run from the same starting code and task inputs;
it is a new experiment, not a model-state rewind.

## Optional explicit records

`scripts/trace.py` remains available for an adapter without saved session output,
or for adding a small explicit annotation/checkpoint. Do not call it after every
skill. Its timestamps are record-writing times, not proof of invocation timing.
Each file has one writer; source evidence determines invocation start order.

```sh
python3 scripts/trace.py init --trace ~/.agent/auto-drew/project-id/task-id/explicit.jsonl \
  --case-id task --label auto-drew --provenance session-review:/path/session.jsonl
python3 scripts/trace.py record --trace ~/.agent/auto-drew/project-id/task-id/explicit.jsonl \
  --event '{"kind":"checkpoint","evidence":["commit-reference"]}' \
  --repo /project --state /project/.engineering/TODO.md
```

The checkpoint helper reads HEAD, status, tracked diff hash and an optional
explicit TODO copy. It does not preserve dirty code or create commits. It never
changes Git state. Annotations use the scorer's invocation/action/question/
decision/outcome fields. Add `finish` only after judging completion and coverage;
export emits one scorer observation. See the eval README for field semantics.
