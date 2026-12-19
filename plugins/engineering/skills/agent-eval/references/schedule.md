# The weekly cycle and its schedule

The slow half of the loop: once a week, gather what is due for review and write a
digest that ends in proposals. [cycle.py](../scripts/cycle.py) runs the existing
read-only commands for one store and lists everything else with its exact
command. It reviews nothing, judges nothing, edits no skill, suite or harness,
registers nothing and sends nothing anywhere. Every decision in the digest stays
with the owner. This is periodic sampling, not an end-of-task ritual.

## Run it by hand first

```sh
python3 /installed/agent-eval/scripts/cycle.py [--profile P] [--store S] plan [options]
python3 /installed/agent-eval/scripts/cycle.py [--profile P] [--store S] weekly [options]
```

`plan` (or `weekly --dry-run`) prints the digest it would write and the commands
it would run. It runs nothing and writes nothing. `weekly` writes
`<store>/cycles/<date>/digest.md` and `digest.json`; a second cycle on the same
date writes to `<date>-2`. The store is `--store`, else the profile's, else
`~/.agent/agent-eval`. Exit status 0 means the cycle ran, whatever it found; 2
means a refusal before anything ran.

| Section | Runs on its own | Only listed |
|---|---|---|
| Sessions to pick from | `intake.py list --unreviewed --since <last cycle> --json` | Reviewing or drafting any of them |
| Rework rescore | `rework.py` for a task with a valid, due `merge.json` | The command for every other scored task without a rescore |
| Saturation and retirement | `evaluate.py validate --ledger` on `--suite` or the profile's suite | Retiring or hardening a case |
| Judge recheck | Reads every `probes.json` in the store | Probing the judge again |
| Trigger and cost | `trigger.py screen` on the skills under `--skills` that changed | `trigger.py probe`, unless `--run-probes` |
| Upstream lock | Compares `--lock` with the last cycle's copy | The ablation of each touched skill; a draft proposal per skill |
| Ledger | Reads the ledger: open proposals, verdicts since the last cycle | Any registration |
| Proposer packet | `propose.py pack`, only with `--proposer-packet` | |
| Store pile-up | `store.py usage --json`: size and unevaluated tasks per project | A review of the unevaluated tasks; `store.py cleanup` after it |

Options:

- `--since ISO` overrides "since the last cycle". With no earlier cycle it is
  the last 7 days.
- `--days N`: the rework window after a merge, 14 by default.
- `--suite PATH`, `--ledger PATH` (default `<store>/ledger.jsonl`).
- `--judge-age-days N` (30) and `--flip-rate R` (0.2): when the newest judge
  probes are older than N days, or a recent packet's pooled flip rate is above
  R or a control was judged wrongly, the digest says to probe the judge again.
  Both thresholds are inferences; no source sets them.
- `--skills DIR`, repeatable: skill directories, or folders searched for them.
  A skill counts as changed when the digest of its files differs from the one
  the last cycle recorded; on the first cycle every skill is new.
- `--probe-queries NAME=PATH`, repeatable: the trigger query file for a skill,
  kept outside every skill (see [triggering](triggering.md)).
- `--run-probes` with `--probe-host`, `--max-runs N` and optionally
  `--probe-runs K`, `--probe-timeout`, `--probe-bin`, `--probe-pass-env NAME`
  and `--probe-host-arg=--flag`: runs the probes of changed skills. Each costs
  queries × runs launches; a probe that would take the cycle past `--max-runs`
  is listed as over budget and not run. Without these flags no probe runs.
- `--lock PATH`: an upstream lock in the `sources` → `commit`, `skills` form.
- `--proposer-packet --proposer-skill DIR --proposer-suite PATH`: prepares a
  packet for the proposer from the split `intake.py split` recorded for that
  suite under `<store>/splits/`. With no recorded split it is skipped: the cycle
  never treats every case as train on the owner's behalf. When `propose.py` is
  not installed beside `cycle.py`, the digest says so.
- `--warn-unevaluated N` (10) and `--warn-mb MB` (500): a project of the store
  has piled up when N or more of its tasks have no score report, or it holds
  more than MB megabytes. Both are conservative defaults; no source sets them.

Commands the cycle runs get the caller's environment without `GH_TOKEN` and
`GITHUB_TOKEN`. A probe goes through the [reference adapter](scoring.md#reference-adapter),
which passes a host only its own login variables.

## The digest

`digest.md` has one section per row of the table above, then a **Commands**
table: every command the cycle ran (with its exit status and the number of agent
launches) and every command it only listed (with the reason). Each run's output
is kept in `logs/` beside the digest.

`digest.json` holds the same, for a script:

```json
{
  "schema_version": 1, "kind": "agent_eval_cycle", "cycle": "weekly", "dry_run": false,
  "started_at": "…", "finished_at": "…", "store": "…", "profile": "…",
  "since": "…", "since_basis": "the last cycle", "cycle_dir": "…",
  "launches": {"max_runs": 20, "used": 6},
  "sections": {
    "sessions": {"status": "ran", "sessions": [{"id": "…", "recorded_at": "…", "host": "codex", "path": "…"}]},
    "rework": {"status": "ran", "ran": [{"task": "…", "summary": {"reworked": 1}}], "listed": [], "refused": [], "not_due": []},
    "saturation": {"status": "ran", "saturated": [{"case": "c1", "runs": 3}]},
    "judge": {"status": "reminder", "packets": [], "reminders": ["…"]},
    "triggers": {"status": "ran", "changed": [], "screen": {}, "probes": [{"skill": "…", "status": "listed", "launches": 6}]},
    "upstream": {"status": "changed", "changes": [{"source": "…", "skill": "…", "change": "changed", "draft_proposal": "…"}]},
    "ledger": {"status": "ran", "open": [], "decided_since": []},
    "proposer": {"status": "off"},
    "store": {"status": "reminder", "piled_up": ["…"], "projects": [{"id": "…", "bytes": 0, "tasks": 12, "unevaluated": 10, "removable_bytes": 0, "pile_up": true, "reasons": ["…"]}]}
  },
  "commands": [{"step": "sessions", "argv": ["…"], "ran": true, "returncode": 0, "launches": 0, "log": "…"}]
}
```

A section's `status` is one of `ran`, `planned`, `listed`, `skipped`, `off`,
`unavailable`, `error`, `reminder`, `ok`, `baseline`, `changed`, `unchanged`,
`empty`, `nothing changed` or `nothing due`. A failed command is an `error` in
its section and does not stop the cycle.

The cycle's state, `<store>/cycles/state.json`, records when it last ran, the
file digests of the skills it watched and a copy of the lock. It is written only
after a `weekly` that finished. Digests, logs and state are readable by their
owner only: they name private session paths.

### Store pile-up and cleanup

Nothing in the store expires. [store.py](../scripts/store.py) says what it holds
and, after a review, what can go:

```sh
python3 /installed/agent-eval/scripts/store.py [--store S] [--ledger L] usage [--json] [--warn-unevaluated N] [--warn-mb MB]
python3 /installed/agent-eval/scripts/store.py [--store S] [--ledger L] cleanup [--project ID | --task ID/TASK] [--json] [--delete --expect DIGEST]
```

`usage` reads only. Per project and task it gives the size, whether the task is
evaluated (a `score.json` or `<label>-score.json` is under it) and its bulky
items, each marked removable or not. `proposals/`, `ablations/` and `cases/`
are reported as groups, not tasks. When a project has piled up, suggest a review
of its unevaluated tasks to the owner; nothing is removed for being old.

`cleanup` lists what the store no longer needs, with a digest of that exact
list (each item's path and size). It deletes only with `--delete --expect
DIGEST`, after the owner has seen the list and agreed, and refuses, deleting
nothing, when the list has changed since that digest. An item is listed only when
a score report in the store cites the run it belongs to (its observation's
`provenance`) and no unscored review still cites it, or when the ledger holds a
verdict for the experiment that made it:

- an adapter run's captures: `workspace/`, `home/`, `session.jsonl`,
  `session/`, `rollout.jsonl`, `stdout.txt` and `stderr.txt`;
- a session copy in the store that a scored review names as its source;
- a blind `packet/`, once `unpack` has copied out every judged observation in it
  and every restored run is scored;
- a proposer packet's `base/` and `agent/` copies and its run captures, once the
  ledger holds a verdict for its `proposal.json`; an ablation arm's `without/`
  copy and run captures once its proposal has one, and the shared `with/` copy
  once every arm has.

It never lists score reports, `report.md`, `review.md`, observations,
`evidence.json`, proposals, `probes.json`, `key.json`, the ledger, the session
index, TODO snapshots or `history.jsonl`. It refuses a `--project` or `--task`
outside the store, and never follows a symlink: one inside the store is removed
as a link, one that leaves the store is refused. Exit status 1 means some item
was refused.

### Record a merge for the rework rescore

Nothing in a review records which commit merged the task, and guessing it from
history would be scanning to guess. To let the cycle run the rescore, the owner
may write `merge.json` in the task directory, `<store>/<project-id>/<task-id>/`:

```json
{"repository": "/absolute/path/to/project", "commit": "<merge sha>", "merged_at": "2026-12-01T16:20:00Z"}
```

The cycle refuses a `merge.json` whose repository is not the project the review's
`evidence.json` names (a worktree counts as its main checkout), or whose commit
does not resolve there. It runs `rework.py` once `merged_at` is at least
`--days` old, and writes `rescore-<time>/rework.json` beside the review runs. A
task with a `rework.json` in any run is rescored and is not listed again. Read
each hit as [session review](session-review.md#rescore-after-n-days) says before
failing a criterion.

### Upstream lock changes

The first time the cycle sees a lock it compares it with the lock's version in
Git before the window, when the lock is in a Git checkout, and otherwise records
a baseline. Afterwards it compares the lock with the last cycle's copy. A skill
counts as touched when it was added, removed, or its entry changed (a different
content hash or path; with no content hash, a different commit).

For each touched skill that is still locked, the cycle writes a draft
`ablations/<skill>/proposal.json` under the cycle directory: a `change` with
`"roles": "external_skill"` and `"held_out": "all"`, unregistered. The digest
lists the local procedure: edit the proposal, register it, run the no-skill arm
twice (the second run is the noise baseline) and the skill arm once with the
[reference adapter](scoring.md#reference-adapter), extract and judge, score, and
`compare --proposal`. `adopt` reads "keep the skill" and `keep` reads "remove
it" ([decision rule](scoring.md#decision-rule)). The cycle never runs an
ablation: it ends in judging, which no scheduled job does. When a skill leaves
the lock, the digest says to probe the triggering of the skills that remain.

## Schedule it from outside the hosts

The only scheduler common to Claude Code, Codex and Copilot CLI is an external
one: cron, launchd, a systemd timer, or a CI schedule. Each host's own scheduler
needs an open session, a running desktop app, or a cloud machine that cannot see
the private store (below). An external scheduler runs `cycle.py weekly` directly.
That needs no agent, no model and no credentials, so the default cycle costs
nothing.

`print-schedule` prints an entry and installs nothing. Arguments for `weekly` go
after `--` and must use absolute paths; the profile, the store and the log are
resolved when the entry is printed. Defaults: Monday 07:17 local time (off the
hour) and the log at `<store>/cycles/schedule.log`. Create the log's directory
before the first run.

```sh
python3 /installed/agent-eval/scripts/cycle.py --store ~/.agent/agent-eval print-schedule --kind cron \
  [--weekday 1 --hour 7 --minute 17] [--log PATH] -- --suite /abs/suite.json --skills /abs/skills
```

- **cron** (Linux, macOS). Add the printed line with `crontab -e`. cron does not
  run a job the machine slept through, and catches nothing up. The line escapes
  `%`, which cron would read as a newline.
- **launchd** (macOS). Save the printed property list as
  `~/Library/LaunchAgents/local.agent-eval.weekly-cycle.plist`; the per-user
  launchd loads that directory at login. A `StartCalendarInterval` job missed
  while the machine slept runs when it wakes; one missed while it was off does
  not. Loading it at once without logging in again (`launchctl bootstrap
  gui/$(id -u) <plist>`) is from the `launchctl` manual, not re-read here.
- **systemd** (Linux). Save the two printed units under
  `~/.config/systemd/user/`, then `systemctl --user daemon-reload && systemctl
  --user enable --now agent-eval-weekly-cycle.timer`. `Persistent=true` runs a
  run missed while the machine was off once the timer is active again. A user
  timer runs only while the user's manager runs; `loginctl enable-linger` keeps
  that manager after logout.
- **Windows.** Copilot CLI's documentation names Task Scheduler as the external
  scheduler on Windows. `print-schedule` prints no entry for it, and none was
  tried.

Do not schedule `--run-probes` unless you mean to spend: a scheduled probe
launches agents with whatever login the adapter can find, every week. If you do,
give `--max-runs`, which the cycle requires anyway, and the host's own spend cap
after `--probe-host-arg=` where the host has one.

### Not on GitHub Actions for this store

A GitHub Actions schedule is an external scheduler too, but on a public
repository it is the wrong place for this cycle. Its runner sees only the
repository: not the private store, its sessions, reviews, ledger or held-out
cases. The repository's logs and artifacts are public, so anything the cycle
printed there (session paths, prompts, case ids) would be published. And a hosted
model run there would need credentials in a public repository's workflow, while
the agent under test must not be able to reach its rubric.

What it can safely do, with no credentials and no agent: compare the upstream
lock and list the touched skills with their local ablation (the upstream watch
does this in its PR body); screen the public skills for always-on cost
(`trigger.py screen`); validate public suites; run the repository's tests. What
it must not do: run `cycle.py weekly` against a store, read or upload sessions,
reviews or held-out cases, run a trigger probe or an ablation, or hold model
credentials for this repository. GitHub's own schedule notes: runs only on the
default branch, can be delayed or dropped at busy times (the start of each hour
especially), has a shortest interval of five minutes, and is disabled on a
public repository after 60 days without activity.

## A host's own scheduler, optional

Each host can also start the cycle, by running an agent whose prompt runs the
command. That costs a model run for work that needs none, so use it only when the
host's scheduler is already where you work. Prompt it narrowly: "Run
`python3 /abs/agent-eval/scripts/cycle.py --store /abs/store weekly`, report the
digest path and stop. Change nothing and act on nothing in the digest." The
digest's decisions remain the owner's.

| Host | Its scheduler | Needs | Can reach the private store | Evidence |
|---|---|---|---|---|
| Claude Code | Desktop scheduled tasks | Desktop app open, computer awake; one catch-up run for a time missed in the last 7 days | Yes, local folder | Documented |
| Claude Code | Cloud scheduled tasks (research preview) | Nothing local; at least hourly | No: a fresh clone in a cloud environment | Documented |
| Claude Code | `/loop`, `CronCreate` | An open, idle session; recurring tasks expire after 30 days | Yes | Documented |
| Codex | App automations | The desktop app running and the project on disk | Yes, for a project automation | Search summary only: unverified |
| Codex | CLI | None found in `codex --help` 0.177.1 | | Help text |
| Copilot CLI | `/every` (alias `/loop`), `/after` | An open interactive session; fixed intervals of 10 seconds to 1 day | Yes | Documented |

**Claude Code.** Desktop scheduled tasks start a new session on schedule: hourly,
daily, weekdays, weekly or a custom cron expression (at most hourly in the form).
They run "only while the desktop app is running and your computer is awake"; on
wake the app starts one catch-up run for the latest time missed in the last
seven days. The task's prompt lives in
`~/.claude/scheduled-tasks/<task-name>/SKILL.md`, and its permission mode is set
per task. Give it Accept edits at most: the cycle writes only in the store. Cloud
scheduled tasks run on Anthropic's infrastructure on a fresh clone of the chosen
repositories, at most hourly, and are "in research preview… behavior, limits, and
API surface may change". Like GitHub Actions, they cannot see the private store,
so they suit only what GitHub Actions suits. `/loop` and the `CronCreate`,
`CronList` and `CronDelete` tools are session-scoped: tasks fire only while that
session runs and is idle, there is no catch-up, and recurring tasks expire 30
days after creation. A weekly loop is not durable.

**Codex.** The Codex app has automations: recurring background tasks that report
findings to an inbox. They can run in the local project or a dedicated
background worktree, and a project automation needs the app running and the
project on disk. Thread automations wake an existing thread on a schedule. This
comes from a search summary of developers.openai.com: the site, and openai.com,
were unreachable from the session that wrote this. It is unverified, and so is
whether the app runs on every platform. The Codex CLI has no scheduler.

**Copilot CLI.** `/every` (alias `/loop`) and `/after` schedule a prompt inside
an interactive session. They "fire only while the session in which they were
created is running"; on `--continue` or `--resume` they are restored. A fixed
interval is 10 seconds to 1 day. For a schedule with no session open, the
documentation itself points to cron, or Task Scheduler on Windows, running
`copilot -p`. For this cycle that is the external route above, without the agent.

## Evidence and limits

Documented, read on 15 December 2026:

- Claude Code: [Run prompts on a schedule](https://code.claude.com/docs/en/scheduled-tasks),
  [Desktop scheduled tasks](https://code.claude.com/docs/en/desktop-scheduled-tasks),
  [Cloud scheduled tasks](https://code.claude.com/docs/en/routines).
- Copilot CLI: `schedule-prompts.md` in `github/docs` at
  2304d40f5228d27e67254131817638a885e00c96, the source of docs.github.com.
  docs.github.com itself was unreachable.
- GitHub Actions schedules: `events-that-trigger-workflows.md` and the reusables
  `actions/schedule-delay.md` and `repositories/actions-scheduled-workflow-example.md`
  in `github/docs` at the same commit.
- launchd and cron on macOS: Apple's archived *Daemons and Services Programming
  Guide*, "Scheduling Timed Jobs" and "Creating Launch Daemons and Agents".
- systemd: `man/systemd.timer.xml` (`Persistent=`, `OnCalendar=`) and
  `man/loginctl.xml` (`enable-linger`) in `systemd/systemd` at
  c8a2b3b1b3dc97d94d32f26346c20e9fd24e4761. freedesktop.org was unreachable.

Unverified: everything above about Codex (search summary only), the absence of a
Codex CLI scheduler (from earlier `--help` notes, not re-run here), `launchctl
bootstrap`, and Windows Task Scheduler.

Executed: `cycle.py` was run against synthetic stores, repositories, skills and
locks with a stand-in for probe launches. The printed cron line was parsed, the
property list was parsed with Python's `plistlib`, and the systemd units were
checked as text. No entry was installed or fired under cron, launchd, systemd or
any host scheduler, and no agent was launched by the cycle.
