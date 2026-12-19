# Case intake: from real sessions to held-out cases

**Host hook records that a session happened → the owner picks one → review it → draft a case → write its criteria
before reading the outcome → fixture and checks → active → split.**

[intake.py](../scripts/intake.py) does four mechanical things. It makes no model call, runs no review, judges
nothing, edits no harness and sends nothing anywhere.

- `record` is run by a host's own hook at the end of a session (or turn). It appends one line of metadata about
  the session the hook payload names to `<store>/sessions.jsonl`.
- `list` shows those sessions, so you choose what to review instead of searching disks.
- `draft` turns one session into a draft case: the first prompt typed, where the session came from and where it
  started. It never writes criteria.
- `split` gives a suite's active cases a stable train or held-out side.

`evaluate.py validate` reads the case fields this adds: `status`, `split` and `origin`.

## What the index is, and what it is not

The index is a list of pointers: which host, which session, where its record was, which project, which event, when,
and the record's size and SHA-256 at that moment. It never holds transcript content: the hook payload's other
fields (Claude Code's `last_assistant_message`, for one) are read and dropped. The record itself stays where the host
keeps it, under the host's own retention: Claude Code deletes transcripts after `cleanupPeriodDays` (30 by default).
Copy one you mean to keep.

It is not a review and does not start one. A session in the index has been seen, not judged. It is not a search
either: `record` indexes only the session its hook payload names, and nothing in intake looks for sessions on disk.
It is not task history. A bundle's cooperative task history links one task's TODO versions to its sessions (see the
profile's guide); the index lists sessions as the host reports them, whatever task they served. Both can point at
the same session.

One index line:

```json
{"schema_version": 1, "id": "4a8cebc77123", "recorded_at": "2026-12-15T08:22:01.756241+00:00",
 "host": "claude-code", "format": "claude", "session_id": "f126090a-…",
 "path": "/home/me/.claude/projects/-home-me-widget/f126090a-….jsonl", "path_source": "payload",
 "cwd": "/home/me/widget-worktree", "project": "/home/me/widget", "project_id": "widget-2a7664b7",
 "event": "session_end", "host_event": "SessionEnd", "reason": "other",
 "present": true, "size": 154677, "sha256": "2899d2d4…"}
```

- `id` is the same for every line about one session (host and session id). `list` shows one row per session,
  from its latest line.
- `format` is the `session.py --format` that reads the record.
- `project` is the main checkout's path: a Git worktree files under its main checkout, as review directories do.
  `project_id` is that project's directory in the store.
- `event` is `session_end` or `turn_end`, whatever the host calls it; `host_event` is the host's own name.
- `path_source` is `derived` when the payload named no record and intake computed the host's documented location
  from the session id (Copilot CLI's `sessionEnd`).
- `present` is false, with no size or hash, when nothing was at the path yet (seen with Copilot CLI, below).
- `registered_as` appears when a hook written for one host ran under another: Copilot CLI running a hook from a
  project's `.claude/settings.json`.

`record` is idempotent: the same host, session, event and bytes are indexed once. A record that grew is indexed
again, so a session can have several lines.

`record` never fails its host. It exits 0 whatever happens, prints nothing a host could put into the conversation,
and writes a failure as one line to `<store>/intake-errors.log`, or to the default store's log when the command
names no store. It reads a record only to hash it. The store directory is created readable by you alone, and the
index and log files too.

## Install the hook

Installing a hook is your decision. `install-hook` prints exactly what it would add and where with `--dry-run`, and
writes only without it:

```sh
python3 /installed/agent-eval/scripts/intake.py install-hook --host claude-code --scope user --dry-run
python3 /installed/agent-eval/scripts/intake.py install-hook --host claude-code --scope user
```

`--host` is `claude-code`, `codex` or `github-copilot`; `--scope` is `user` or `project` (`--project DIR`, default the
working directory). It merges into existing configuration and removes nothing. It refuses, and changes nothing,
when the file is not plain JSON (a comment, for one), when the structure is not the documented one, or when another
intake hook is already configured there. Running it twice adds nothing. The command it writes names this Python,
this script and the store resolved now (`--store`, else the profile's, else `~/.agent/agent-eval`), so every
session lands in one index wherever it ran. `--event` chooses another event, for example `Stop` to index each turn.
POSIX shells only: the snippets below need adapting for PowerShell, and Windows is untested.

### Claude Code

| | |
|---|---|
| Event | `SessionEnd`. Its payload carries `session_id`, `transcript_path`, `cwd`, `hook_event_name` and `reason`. `Stop` carries the same fields per turn. |
| Where | User: `~/.claude/settings.json` (`$CLAUDE_CONFIG_DIR/settings.json` when set). Project: `.claude/settings.local.json`, which stays on your machine. |
| Time limit | `SessionEnd` hooks share a 1.5-second budget unless a hook sets its own `timeout` (up to 60). The snippet sets 10. |
| Evidence | **Documented** (code.claude.com hooks reference, read 15 December 2026). **Observed with a hosted model**: Claude Code 2.1.347, one `claude -p` run from a project with the hook in `.claude/settings.local.json`. `Stop` and then `SessionEnd` fired with the documented fields; the transcript grew between them; intake indexed both. |

```json
{
  "hooks": {
    "SessionEnd": [
      {"hooks": [{"type": "command", "timeout": 10,
        "command": "/usr/bin/python3 /installed/agent-eval/scripts/intake.py record --host claude-code --event SessionEnd --store /home/me/.agent/agent-eval"}]}
    ]
  }
}
```

Prefer user scope. Copilot CLI also runs hooks from a project's `.claude/settings.json` and
`.claude/settings.local.json` in a folder you trust, and never reads `~/.claude`.

### Codex

| | |
|---|---|
| Event | `SessionEnd`. Its payload carries `session_id`, `transcript_path` (null for an ephemeral session, which is then not indexed), `cwd`, `hook_event_name` and `reason` (always `other`). `Stop` adds `turn_id`, `model` and `last_assistant_message`. |
| Where | User: `~/.codex/hooks.json` (`$CODEX_HOME/hooks.json`). Project: `<project>/.codex/hooks.json`. This file sits in the working tree: keep it out of commits. |
| Trust | Codex runs a hook from `hooks.json` only after you review and trust it: start `codex`, open `/hooks`, trust it. A project's `.codex` configuration also loads only in a trusted project (`codex exec --trust`). `codex exec --dangerously-bypass-hook-trust` runs untrusted hooks for one run; it is meant for automation that vets its hooks. |
| Time limit | Codex clamps a `SessionEnd` hook to 3 seconds and says so in the run's output; the snippet sets 3. |
| Evidence | **Read in source**: openai/codex at 6b5312b8 (15 December 2026): the hook input schemas, `hooks.json` discovery per configuration layer, and the trust states. The developers.openai.com hooks page could not be read from here. **Observed with a stand-in model**: codex-cli 0.177.1, `codex exec`. The untrusted hook did not run; with the bypass flag `Stop` and `SessionEnd` fired at the end of `codex exec`, with the documented fields and the rollout path. Untrusted project configuration was skipped with a warning naming `codex exec --trust`. Trusting through `/hooks` was not exercised. |

```json
{
  "hooks": {
    "SessionEnd": [
      {"hooks": [{"type": "command", "timeout": 3,
        "command": "/usr/bin/python3 /installed/agent-eval/scripts/intake.py record --host codex --event SessionEnd --store /home/me/.agent/agent-eval"}]}
    ]
  }
}
```

### Copilot CLI

| | |
|---|---|
| Event | `agentStop`, at the end of each turn: its payload carries `sessionId`, `timestamp`, `cwd` and `transcriptPath`. `sessionEnd` carries no transcript path; intake then uses the documented location `$COPILOT_HOME/session-state/<sessionId>/events.jsonl` (`~/.copilot` by default) and marks the line `derived`. |
| Where | User: a file of its own, `~/.copilot/hooks/agent-eval-intake.json` (`$COPILOT_HOME/hooks/`). Project: the `hooks` block of `.github/copilot/settings.local.json`, normally git-ignored. Repository hooks run only in a trusted folder. |
| Time limit | 30 seconds by default; the snippet sets 10. |
| Evidence | **Documented** (github/docs `hooks-reference.md`, main, read 15 December 2026; `copilot help hooks` and `help environment`, 1.0.125). **Observed with a stand-in model**: Copilot CLI 1.0.125 in its documented offline mode, `copilot -p --trust-folder`. `agentStop` and `sessionEnd` fired with the documented camelCase fields; Claude-format `Stop` and `SessionEnd` hooks from the project's `.claude/settings.json` fired too, with snake_case fields and no transcript path on `SessionEnd`; every hook saw `COPILOT_CLI`, `COPILOT_HOME` and `COPILOT_PROJECT_DIR`. The project-scope block in `.github/copilot/settings.local.json` ran only with the folder trusted. **The event log did not exist yet when the hooks ran** in one run and was partly written in another: Copilot wrote it as the process ended. Such a line has `present: false` or a size smaller than the final record; `list` shows the record's state now, and `draft` hashes what it reads. Not observed: an interactive session. |

```json
{
  "version": 1,
  "hooks": {
    "agentStop": [
      {"type": "command", "timeoutSec": 10,
       "bash": "/usr/bin/python3 /installed/agent-eval/scripts/intake.py record --host github-copilot --event agentStop --store /home/me/.agent/agent-eval"}
    ]
  }
}
```

**One session, recorded once.** A Claude Code hook in a project's `.claude/` also runs under Copilot CLI. intake
tells the host from the record's location (`~/.claude/projects/…`, `…/rollout-*.jsonl`,
`…/session-state/<id>/events.jsonl`), then from the variables Copilot gives every hook, then from `--host`. So such a
run is indexed as the Copilot session it was, under the same id as your Copilot hook's lines, and `list` shows it
once. The same event with the same bytes through both registrations is one line. To avoid even the extra lines,
install the Claude Code hook at user scope.

## Choose a session

```sh
python3 /installed/agent-eval/scripts/intake.py list --unreviewed --since 2026-12-01
python3 /installed/agent-eval/scripts/intake.py list --project /path/to/project --host codex --json
```

Newest first. Each row has the entry id, the latest time, host, project, events, size at recording, whether it is
reviewed, the record's state now (`unchanged`, `changed`, `written after the hook`, `missing`) and the path.
**Reviewed** means a review run in the store extracted it (its `observation.json` provenance names the path) or a
draft cites it. A review kept outside the store does not count.

Pick a session where something went wrong that matters: a correction the person had to make, a failed outcome
check, a rework. Review it first with [session review](session-review.md): extraction, task boundaries, what failed
and at which layer. Read [improvement](improvement.md) for whether the failure recurs. A case is worth drafting when
it captures a failure you expect to see again, or a boundary next to one.

## Draft a case

```sh
python3 /installed/agent-eval/scripts/intake.py draft --entry 4a8cebc77123 \
  --review <store>/<project-id>/<task-id>/<run-id> --id queue-retry-limit
python3 /installed/agent-eval/scripts/intake.py draft --session /path/rollout.jsonl --format rollout
```

The draft goes to `<store>/<project-id>/cases/<id>.json`, or to the exact new file `--output` names. Naming a file
inside a Git repository with a remote is allowed, with a warning: a draft holds a private prompt. It refuses to
overwrite. It is a suite of one case:

```json
{
  "schema_version": 1,
  "draft": {"warnings": ["…trim it to the task…"], "next": ["Write outcome_criteria before reading…"]},
  "scenarios": [{
    "id": "queue-retry-limit",
    "prompt": "Fix the retry bug in the queue worker.",
    "status": "candidate",
    "origin": {
      "host": "claude-code", "format": "claude", "session_id": "f126090a-…", "path": "/home/me/.claude/projects/…",
      "sha256": "2899d2d4…", "size": 154677, "drafted_at": "2026-12-15T08:30:00+00:00",
      "prompt_evidence": "/home/me/.claude/projects/…:2", "index_entry": "4a8cebc77123",
      "review": {"path": "<store>/…/review.md", "sha256": "…"},
      "start": {"cwd": "/home/me/widget", "git_branch": "main", "cli_version": "2.1.347"}
    },
    "outcome_criteria": []
  }]
}
```

- `prompt` is the first message a person typed, verbatim. Harness context in the user role is skipped (Claude
  Code's injected reminders, Codex's `<environment_context>` and AGENTS.md blocks). **Read it and trim it to the
  task**: remove secrets, private paths, later requests and anything that states the expected outcome. A
  `codex exec --json` stream need not repeat the prompt; the draft then says so and leaves it empty.
- `origin.sha256` is the hash of the bytes the draft read. `indexed_sha256` appears when it differs from the index.
- `origin.start` is where the session started, as far as its records say:

  | Format | Recorded |
  |---|---|
  | `claude` | working directory, branch, CLI version. No commit. |
  | `rollout` | working directory, commit, branch, repository URL, CLI version |
  | `copilot` | working directory, Git root, branch, head commit, repository when the host names one, CLI version |
  | `exec` | nothing |

  These come from the records, not from a check of the repository. A commit recorded at session start is not
  proof that the working copy was clean then.
- `outcome_criteria` is empty, and the draft does not validate until you write them. Intake never writes
  criteria.

Then, in this order:

1. **Trim the prompt** to the task the case tests.
2. **Write the outcome criteria before reading how the session ended.** Take them from the requester's own words
   and the task's done criteria as first written, not from the outcome, later commits or the review's account of
   them: criteria written after seeing results inherit the agent's own targets. Classify each `intent`,
   `destination` or `proxy`, and try to break it ([freeze outcome
   criteria](session-review.md#freeze-outcome-criteria-before-reading-outcomes)). If you have already read the
   outcome, say so in the case: a retrospective rubric is labelled, not hidden.
3. **Give it a fixture and checks.** `--fixture-from-git REPO --commit SHA` materialises a commit's tree as the
   fixture with `git archive`: no checkout, no Git hooks, your working copy untouched. It defaults to the commit
   the session recorded, when it recorded one. It refuses, and removes what it extracted, when the tree holds
   rubric material, as `validate` does. A fixture is the committed tree only: uncommitted work at the session's
   start is not in it. Write a `check` for each criterion a command can decide ([fixtures and
   checks](scoring.md#fixtures-and-checks-for-a-case-a-machine-can-start-and-decide)); keep graders beside the
   suite, never in the fixture.
4. **Make it active** (`"status": "active"`) and move it into the suite it belongs to, in the store. Run
   `evaluate.py validate`.
5. **Mark its split** with `intake.py split`.

## Case status, origin and split

Three optional fields on a scenario; its variants share them:

- `status`: `candidate` (drafted, not yet run), `active` (in use) or `retired` (kept for the record, no longer
  run), which needs `retired_reason`.
- `origin`: an object naming the session the case came from. `validate` checks only that `host`, `format`,
  `session_id` and `path` are strings and `sha256` is a SHA-256 digest when present.
- `split`: `train` or `held-out`.

`validate` reports how many cases have each status and split, and warns about an active case with no fixture or no
check: a judge has to start or decide every run of it. A suite that declares none of these fields validates as it
did before.

**Held-out cases stay private.** `validate` refuses a suite with any held-out case when the suite file is inside a
Git working tree that has a remote, unless you pass `--allow-public-held-out`. A remote URL is all a local check
has, and it does not say whether the repository is public: every remote counts as possibly public. A repository
with no remote, or no repository, passes. Git-ignored files are not exempt: an ignore rule can be overridden.

**Saturation.** With `--report` (a scored report from `score --json`, repeatable) or `--ledger` (the scored reports
the ledger's verdicts cite, skipped if changed since), `validate` lists active cases that passed every usable,
unexposed run, with at least `--saturation-runs` such runs (3 by default; no source publishes a threshold). A
saturated case no longer tells versions apart. The report recommends retiring it with a reason or making it
harder. It changes nothing.

## Split train and held-out

```sh
python3 /installed/agent-eval/scripts/intake.py split --suite <store>/suites/widget.json --seed 0
python3 /installed/agent-eval/scripts/intake.py split --suite <store>/suites/widget.json --seed 0 --write
```

Only active cases are split. A split a case already declares is kept. Within each stratum (`--stratify`, default
`category`), unassigned cases fill the stratum's held-out share (`--fraction`, default 0.3, rounded) in an order
fixed by the seed and each case id, so the same seed gives the same split, and once written, adding a case moves
no other case. The result goes to `<store>/splits/<suite>-<hash>.json`, and the command prints the cases a proposer
may read (train) and those it may see only as scores (held-out). The suite file changes only with `--write`, which
refuses, like `validate`, to put held-out cases into a repository with a remote.

Keeping held-out cases from a proposer is a matter of what you hand it: give it the train cases' transcripts and
the held-out cases' scores, never their prompts, criteria or runs. An agent under test must reach neither.

## Privacy

Session records can hold secrets: tool output, file contents, tokens a command printed. The index holds paths and
hashes, never content, but a path names a project and a hash identifies a file. A draft holds a prompt verbatim
until you trim it. Keep the store private. Nothing in intake sends anything over a network. Do not commit drafts,
held-out cases or the index to a public repository; `validate` and `split --write` refuse held-out cases in one
whose visibility they cannot establish.

## Evidence and limits

- **Documented and observed**: Claude Code (hosted model, one run), Codex and Copilot CLI (stand-in model) hook
  firing, payload fields and record paths, as in each host's table.
- **Read but not exercised**: Codex's `/hooks` trust review; Copilot CLI's sandboxed sessions, where hooks run
  inside the sandbox and may need access granted to the store; Claude Code cloud sessions, which do not read
  `~/.claude/settings.json`.
- **Unverified**: an interactive Copilot CLI session's record timing at `agentStop`; Windows; record formats
  after these versions (Claude Code 2.1.347, codex-cli 0.177.1, Copilot CLI 1.0.125). Hosts change their record
  formats without notice: `draft` reads them with `session.py`'s compatibility readers.
