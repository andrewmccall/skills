# Engineering evaluation checks

The installed evaluation capability is
[agent-eval](../../skills/engineering/agent-eval/SKILL.md), a generic evaluator of
saved agent sessions. Its scripts and reference guides live inside that skill;
there is no separate repository runtime. Invoke `$agent-eval` to review sessions,
run the scripts and follow its improvement method when the evidence earns a
change.

See [session review](../../skills/engineering/agent-eval/references/session-review.md),
[scoring/metrics](../../skills/engineering/agent-eval/references/scoring.md),
[improvement](../../skills/engineering/agent-eval/references/improvement.md) and
[profiles](../../skills/engineering/agent-eval/references/profiles.md).

What is specific to Auto Drew is split by who may read it:

| Where | What | Installed |
|---|---|---|
| `skills/engineering/auto-drew/eval/` | The profile: capability catalogue, store and review guide | Yes, with `auto-drew` |
| `evals/engineering/suites/` | The frozen suites: expected routes, budgets and outcome criteria, and the synthetic contract observations. Also `agent-eval.json`, a prospective suite for the evaluator's own improvement method | No |
| `evals/engineering/tests/` | Repository tests | No |

An agent under test can read every installed file, so the suites stay here.
`test_installed_eval.py` fails if a suite appears in any skill. This repository is
public: when an adapter runs these suites against a live agent, block its GitHub
hosts for that agent and state it in `--isolation`.

From the repository root:

```sh
python3 -m unittest discover -s evals/engineering/tests -v
python3 skills/engineering/agent-eval/scripts/evaluate.py \
  --suite evals/engineering/suites/scenarios.json validate
python3 skills/engineering/agent-eval/scripts/evaluate.py \
  --suite evals/engineering/suites/continuation.json validate
python3 skills/engineering/agent-eval/scripts/evaluate.py --profile none \
  --suite evals/engineering/suites/agent-eval.json validate
python3 skills/engineering/agent-eval/scripts/evaluate.py \
  --suite evals/engineering/suites/scenarios.json score \
  --observations evals/engineering/suites/contract.jsonl \
  --report /tmp/contract.md --json /tmp/contract.json --strict
```

The scorer finds the Auto Drew profile beside `agent-eval` and takes the catalogue
from it. The 71-prompt contract is synthetic scorer validation, not measured agent
performance. CI also validates that generated marketplace skills equal the
canonical collection. Real-session scores require judged evidence and coverage.

The instruction-rewrite boundary case earns `writing-for-agents` directly. Older
rubrics forbade that route; compare candidate behaviour only with a matching
frozen rubric, rather than reading this contract correction as agent improvement.

The separate [continuation suite](suites/continuation.json)
retains prospective regression and scope cases from the reviewed MCP session.
It includes material interface, conflicting domain-concept and system-shape cases
that require the corresponding specialist, beside settled-slice negative cases.
It also covers direct principle application, full-context checks and instruction
review through `writing-for-agents`. Principle reads are not inferred invocations.
It has no synthetic success observations or live fixtures. Use fresh paired runs
to measure instruction changes; its validation checks only rubric structure.

The suite also retains four frozen boundary cases from the joint-delivery review:
joint TODO completion, an explicitly local-only slice, current documentation and
decision coverage, and a routine change requiring no ADR. Their source is a
regression suite saved with that review in the owner's private store.
The saved review motivates the instruction changes; these prospective cases do
not establish improved candidate behaviour.

Four prospective cases from a corpus review of one project (2026-12) cover lessons
R1–R3: a spec target moved to fit the result, a fix that has not reached where
the user saw the defect, a guard whose failure path never ran, and a flake fix
without a bounding run count. Their criteria carry `kind` and `severity`. They
have no recorded agent outcomes. `test_rework.py` checks the rework rescore on a
temporary Git repository.

Diagram Design has prospective cases for a designed architecture artifact, a
single relationship better explained in prose, and an existing Mermaid diagram
whose format already meets the request. These have no recorded agent outcomes;
suite validation does not establish a routing improvement.

PR follow-through has prospective cases for pending checks after a new push,
checks-only completion, watching a human-owned merge, an authorised merge,
reusing a background watcher, unavailable scheduling and explicitly local-only
work. These cover completion and permission boundaries, with no recorded agent
outcomes or claim of measured improvement.

Two further prospective diagram cases cover paired editable light/dark output
and preservation of an existing work-project profile. The preview builder has
repository tests for standalone exports, saved-profile edits and contrast
rejection. A further prospective case requires invoking the installed upstream
skill for a new sequence diagram rather than substituting the fixed style-preview
builder. These test artifacts and define routing expectations, not measured agent
routing quality.

Seven prospective cases cover [leaving no residue](../../skills/engineering/auto-drew/references/leave-no-residue.md),
bringing the suite to 45. Three are positive: a losing worktree and branch removed
or reported after competing fixes, a raw capture kept out of the repository while
its finding is documented, and a legacy import banned by a check, not a prose
rule. Three are boundaries: another task's worktree left alone when asked to tidy
up; its pair, a delegate's leftover worktree and branch removed by the parent
while what the hand-back cites stays; and requested evidence kept through
cleanup. One is negative: a note no check could enforce stays a note. Most
residue criteria can be decided with `git` once a fixture exists; none exists
yet, there are no recorded agent outcomes, and nothing here claims an
improvement. `test_task_history.py` covers the mechanics: the private task
store, the TODO's Git state (reported without a warning, since task state may be
committed for evals read from branches), the store pile-up note, and
`task.py --residue` on temporary repositories, including one whose configuration
names programs for git to run. `test_store.py` covers `store.py`: what cleanup
lists, that it deletes only with `--delete` and the digest of the list the owner
saw, that unevaluated work and kept records stay, and that paths outside the
store and escaping symlinks are refused.

## The evaluator's own improvement method

`agent-eval` no longer hands its improvement work to the upstream `retro` and
`reflect` skills: its method is
[improvement](../../skills/engineering/agent-eval/references/improvement.md).
`test_improvement.py` checks the structure of that fold: no route to either
upstream skill, every remaining `../<name>/SKILL.md` route pinned by the
committed lock, and links that resolve.

[agent-eval.json](suites/agent-eval.json) holds six prospective boundary cases
for the method: a standalone review whose evidence earns an environment fix, a
review whose result is `keep`, a requested instruction change for a tool fault,
a transcript that addresses the reviewer, missing child runs, and a lesson the
target already states. It declares no routes, so it validates with
`--profile none`. Each case's `notes` describes the fixture a live run would
need; no fixture exists yet. There are no recorded agent outcomes: validation
checks rubric structure, and nothing here measures how an agent applies the
method.

A live run puts the evaluator itself under test, so the agent needs the skill
while the suite and earlier reviews stay out of its reach. The reference adapter
refuses a workspace that holds the eval skill: install the skill at user level
for such a run and say so in `--isolation`.

## Evaluator integrity and the reference adapter

`test_eval_integrity.py` covers the checks that keep a measurement honest: rubric
markers found in a session, exposed runs excluded from every rate, the isolation
statement an adapter run must carry, blind packing and unpacking, the judge
probes (planted controls and duplicated runs) and the shape of an improvement
proposal (`keep`, or `change` with a cue, lesson and evidence per lesson, and an
optional retest written before it runs). `test_measurement_trust.py` covers
repeated attempts, unusable runs, the task success interval, the suite
fingerprint and what a comparison reports. `test_paired_comparison.py` covers the
per-case paired differences in outcome, time and tokens, and
`test_declared_checks.py` the fixtures, declared checks and the `check` command,
including the environment a check runs in. `test_decision_rule.py` covers the
noise floor, the ordered decision rule (including the reversed roles that decide
an external skill), pre-registration and the experiment ledger.
`test_trigger.py` covers the trigger probe and the skill cost screen against
stand-in hosts. `test_intake.py` covers the session index a host hook feeds,
drafting a case from a session, the case status, origin and split fields,
the held-out refusal, saturation and hook installation into temporary homes.
`test_propose.py` covers the proposer's packet, the held-out leak and copy
refusals and its collection, with stand-in hosts; one hosted Claude Code run on a
synthetic packet showed that collection works on a real agent's output, not that
its proposals are good. `test_ablation.py` covers rule ablation: its selectors, the stored copies, the
`rule` role and its verdicts. `test_cycle.py` covers the weekly cycle's digest, its launch cap and the
schedule entries it prints, and the script the Upstream watch uses to add a
"Behavioural check, to run locally" section to its PR body.
`validate` now also prints a
`Runnable:` line counting the cases that declare a fixture and the criteria that
declare a check; on the frozen suites both are zero. `test_adapter.py` drives the reference
adapter against stand-in host CLIs. None makes a model call.

Execution evidence, all from December 2026:

| Host | Run | Not run |
|---|---|---|
| Claude Code | Hosted model, 2.1.347, through the adapter with the neutral workspace and a clean home: three short runs. Without `--skill` only the host's built-in skills were listed; with it the skill was listed with its description, and one run applied it through the `Skill` tool. Tokens read from the transcript equalled the host's own total | Attempts, probes and checks with a live agent; sub-agent usage |
| Codex | Stand-in model, codex-cli 0.177.1, through the adapter with a clean home: the request the CLI sent showed installed skills by name and file path only, no description (`--disable omit_skill_descriptions` adds them), and four bundled skills in every clean home. `session.py` read the stream and the saved rollout, with usage | Any run with a hosted model; child rollouts |
| Copilot CLI | Stand-in model, 1.0.125, in its documented offline mode through the adapter, with and without `--skill`: skills were listed with descriptions, and usage records were in the saved event log | Any run with a hosted model; skill, subagent and error events, which follow the schema the CLI ships and were not seen in a file |

The intake hook (`intake.py record`) fired at the end of one hosted Claude Code
session (Stop, then SessionEnd), and against the stand-in model at the end of
`codex exec` (Stop and SessionEnd, once its hooks were trusted) and of a Copilot
CLI run (agentStop and sessionEnd, in a trusted folder; the event log was written
after the hook ran). Codex's interactive hook trust screen and Copilot's
interactive mode were not exercised.

None of this is a measurement of Auto Drew or of any agent's behaviour.
