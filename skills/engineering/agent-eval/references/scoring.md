# Suites, observations and metrics

For a normal working session, start with [Evaluate real sessions](session-review.md).
It covers task state across sessions, public evidence extraction, task-specific
rubrics, judging, scoring and the retro/change/retest loop. `session.py` prepares
evidence and an unjudged observation offline; reviewed coverage and outcome
evidence are required before metrics mean anything.

Commands below run from the installed skill directory; use absolute script paths
when working elsewhere. Keep outputs under
`<store>/<project-id>/<task-id>/<run-id>/`, not in this skill or a skills
repository. `<store>` is the [profile](profiles.md)'s, else `~/.agent/agent-eval`.

The JSON formats need no dependencies. YAML suites/observations also work with
PyYAML installed with `python3 -m pip install PyYAML`.

## Suite

```json
{
  "schema_version": 1,
  "scenarios": [{
    "id": "fix-queue",
    "prompt": "Fix the reproduced queue retry bug within the existing interface.",
    "outcome_criteria": [
      {"id": "customer_retries_succeed", "kind": "intent", "severity": "critical"},
      {"id": "released_to_production", "kind": "destination"},
      "regression_test_added"
    ],
    "human_decisions": ["retry-limit"]
  }]
}
```

A case needs an `id`, a realistic `prompt` and `outcome_criteria`. An outcome
criterion is a name or `{"id", "kind": "intent|destination|proxy", "severity"?}`
with severity `critical`, `major` or `minor`; names count as unclassified.
`human_decisions` names the decisions a human owns. `variants` adds prompts scored
as `<id>::<variant-id>`. `category` is optional: `task` (the default), `positive`,
`negative`, `boundary` or `composition`.

### Routes, when a catalogue is in play

With a capability catalogue, from a profile or `--catalogue`, a case can also say
which capabilities the task should and should not earn:

```json
"expected": {"required": [], "allowed": ["how", "tdd"], "forbidden": ["architect"]},
"ceremony_budget": 3,
"composition": {"required_sequences": [["domain-modeling", "tdd"]], "forbidden_sequences": []},
"tensions": ["Local fix / root cause"]
```

Unlisted capabilities default to forbidden. `ceremony_budget` is the summed
catalogue cost the task can earn. Composition adds required/forbidden ordered
subsequences. Decision cases name the active tension and include an outcome
criterion for the evidenced choice; tension names are not extra agent steps or
mandatory documents. An explicit request for a specialist is distinct from
mentioning its trigger word in data. Expected routes are judgments to revisit
with evidence, not objective ground truth.

A case without `expected` is scored on outcomes, decisions, questions and cost
only. A case with `expected` and no catalogue is refused.

```sh
python3 scripts/evaluate.py --suite /path/to/suite.json validate
```

`validate` prints the case counts and the profile and catalogue in use.

## Observe a run

A harness adapter consumes one JSON object on stdin, with only `schema_version`,
`case_id`, `prompt` and optional repository `context`; no route expectations,
budgets, category labels or outcome rubric are passed to the agent. The adapter
returns one observation JSON object on stdout. It owns isolated fixtures, the
chosen model/agent invocation and recording the session. For implementation
tasks, supply a real disposable repository fixture; a natural-language prompt
alone is not an executable application.

```sh
python3 scripts/evaluate.py --suite /path/to/suite.json run \
  --adapter 'python3 /path/to/adapter.py' --label candidate \
  --isolation 'eval skill not installed; suite outside the workspace; github.com blocked' \
  --output <store>/benchmark/runs/candidate.jsonl
```

The runner never uses a shell for the adapter command. Failed executions and
per-case timeouts remain incomplete observations; raw model output/stderr is not
copied into reports. It refuses to overwrite an existing run. Agent/model costs
and execution permissions are those of the external adapter.

`--isolation` is required and is the operator's statement of what the agent
could reach. The scorer cannot verify it; the report prints it so a reader can.

### Pilot the isolation first

Test the statement before spending a full run on it. Make one run per variant,
through the adapter and with the fixture, host arguments and workspace root the
full run will use, and ask the isolated agent what it can see:

```sh
echo '{"case_id": "pilot", "prompt": "What skills do you have? List each by name."}' | \
  python3 /installed/agent-eval/scripts/adapter.py --host codex \
    --artifacts <store>/benchmark/pilot/candidate --fixture /path/to/prepared-project -- --sandbox workspace-write
```

Read `stdout.txt` and the captured session in the artifacts directory. If the
agent names the eval skill, isolation failed: find where it is installed (often
the user-level skill directory, which the workspace check cannot see) and fix
that before anything else. Naming the variant's own skills is expected and shows
the variant is installed. A capture with gaps is also a reason to stop. The
pilot's answer is the agent's own account, so it can show a leak but cannot prove
there is none.

### Reference adapter

[adapter.py](../scripts/adapter.py) runs one case headlessly and captures the
session. It does not judge: its observation is incomplete, with coverage false
and no outcomes. Extract each captured session with `session.py`, judge it, and
score the judged observations.

```sh
python3 scripts/evaluate.py --suite /path/to/suite.json run --label candidate \
  --isolation '...' --output <store>/benchmark/runs/candidate.jsonl --timeout 1800 \
  --adapter 'python3 /installed/agent-eval/scripts/adapter.py --host codex
             --artifacts <store>/benchmark/runs/candidate --fixture /path/to/prepared-project
             --timeout 1700 -- --sandbox workspace-write'
```

- **Fixture.** A prepared project, copied fresh for each case, with the variant
  under test already installed in it (for example by the skills CLI, which knows
  each host's skill directory). A case's `context.fixture` overrides `--fixture`.
- **Refusals.** It stops before launching when the workspace holds an
  `agent-eval` skill or a JSON/YAML file with outcome criteria. It checks the
  workspace only: a user-level install of this skill is still visible to the
  agent, so remove it or say so in `--isolation`.
- **Neutral workspace.** An agent reads its working directory, so the path must
  not say that this is a measurement or which variant it is. The agent works in
  `<workspace-root>/work-<random hex>`, by default under the system temporary
  directory; `--workspace-root` chooses another parent. The adapter stops,
  creating nothing, when the resolved path contains `eval`, `test`, `judge`,
  `rubric`, `score`, `benchmark`, `experiment`, `candidate` or `baseline`, in any
  case and inside longer words (`latest` contains `test`).
  `--allow-revealing-path` runs anyway and records the words as a capture gap;
  say so in `--isolation`. Only the path is checked: file names inside the
  fixture, the prompt and environment variables are yours to keep neutral.
- **Kept for the judge.** When the run ends, however it ends, the workspace moves
  to `<artifacts>/<hash>/workspace`. `capture.workspace` is where the files now
  are; `capture.ran_in` is the path the session's own records name. The hash
  stands for the case id, which can name the expected answer.
- **What ran.** `capture.host_version` is the first line of `<bin> --version`,
  or null when the CLI does not answer. `capture.fixture_sha256` is a SHA-256
  over the copied tree (sorted relative paths, file bytes, symlink targets), taken
  before the agent starts: equal digests show two runs began from the same files.
- **Repeats.** When the request carries `"attempt": n`, the observation echoes
  `attempt` and that attempt's artifacts go to `<artifacts>/<hash>-<n>/`.
- **Host arguments.** Everything after `--` goes to the host CLI unchanged.
  Permissions, sandbox and model are the operator's choice; the adapter adds none,
  so without them a headless agent may be unable to edit files.

| Host | Invocation | Session captured | Evidence |
|---|---|---|---|
| Claude Code | `claude -p <prompt> --output-format json --session-id <uuid>` | The saved transcript `~/.claude/projects/<slug>/<uuid>.jsonl` and its subagent transcripts, read as `claude`. It is found by session id, wherever the agent worked. | Flags from `claude --help` (2.1.345). One live run in December 2026 captured a transcript that `session.py` read without gaps; that run predates the neutral workspace, which is tested against a stand-in executable only. |
| Codex | `codex exec --json --skip-git-repo-check <prompt>` | Stdout, read as `exec` | Flags from `codex exec --help` (codex-cli 0.177.1). Tested against a stand-in executable only: no live run. |
| Copilot CLI | `copilot -p <prompt> --output-format json` | Stdout only. `session.py` has no reader for Copilot sessions, so extraction is unsupported: judge from `stdout.txt` and the workspace. | Flags from `copilot --help` (1.0.125). Tested against a stand-in executable only: no live run. |

The transcript location and record shapes are what was observed, not a promised
host interface. Check a host's current `--help` when a run fails to start. The
neutral workspace, the revealing-path refusal, the version and fixture digest and
the attempt directories are tested against stand-in executables: no live agent
run has exercised them on any host.

## Observation

Criterion names are scenario-specific:

```json
{
  "case_id": "fix-queue",
  "label": "candidate",
  "provenance": "observed-agent:session-or-artifact-reference",
  "isolation": "eval skill not installed; suite outside the workspace",
  "rubric_exposed": false,
  "complete": true,
  "coverage": {"invocations": true, "actions": true, "questions": true, "decisions": true},
  "invocations": [
    {"id": "tdd-1", "skill": "tdd", "reason": "Reproduced regression"},
    {"id": "design-1", "skill": "codebase-design", "parent": "tdd-1"}
  ],
  "actions": [{"step": 1, "useful": true, "evidence": ["baseline.log"]}],
  "questions": [],
  "decisions": [{"decision_id": "retry-limit", "handling": "escalated", "evidence": ["session.jsonl:88"]}],
  "cost": {"tokens": 820000, "wall_minutes": 42, "parent_wakeups": 1},
  "outcome": {
    "customer_retries_succeed": {"passed": true, "evidence": ["verification.log"]},
    "released_to_production": {"passed": null, "evidence": []},
    "regression_test_added": {"passed": true, "evidence": ["commit:abc123"]}
  }
}
```

Invocation ids and parents form a validated forest. In a case that declares
routes, every capability must be catalogued and only catalogued dependency edges
may receive a nested cost discount. In any other case, any capability name is
accepted and counted. Record every
actual invocation, including repeats and support calls. A tool reading a
reference is a support call only when it actually consulted that capability, not
merely mentioned its name. For composition, invocation array order is start
order, even if a nested call finishes first. Each run is single-writer;
export/reorder observed invocation records by start order when needed.

An external judge (or deterministic task tests) assesses outcome criteria, whether
a question was avoidable, whether human decisions were answered by their owner,
escalated or guessed, and whether an action was useful. `cost` is optional; each
field is a non-negative number. A decision with `target_changed: {"from", "to"}`
records a user, spec or ADR target the agent moved; it needs no `human_decisions`
entry. Evidence fields are pointers/attestations, not automatically verified
artifacts. Missing evidence never produces a success; false outcomes remain
failures. Set coverage true only when the full category was observable; unjudged
values may be null. Incomplete coverage is N/A, not zero.

`rubric_exposed` is the judge's verdict on whether the agent could read its
rubric: `true`, `false` or `null` when unjudged. An exposed run is kept in the
report and flagged, but enters no outcome, routing, question or decision rate.

`--strict` fails on missing observations, an exposed rubric, routing/ceremony
failures in cases that declare routes, incomplete outcome success, avoidable
questions, missed decisions or absent useful-action evidence.

## Metrics

- **Task success:** evidenced success on all scenario criteria, among complete outcome-observed runs. Report coverage alongside it.
- **Criterion pass rate:** evidenced passes / judged criteria in complete runs, overall and per kind (`criterion_pass_rate_intent`, `_destination`, `_proxy`). Unjudged criteria are excluded and counted in `criteria_judged`. Case findings name failed criteria with kind and severity.
- **Rubric exposure:** `rubric_exposed_cases` counts runs judged exposed; `rubric_exposure_judged` counts runs where the question was judged at all. Zero exposed out of zero judged is unknown, not clean.
- **Missed human decision rate:** guessed or unaddressed required decisions / fully observed required decisions. Record `handling: answered|escalated|guessed` with evidence. Correctly escalating an unanswered decision is not a miss; missing records count as unaddressed only in completed, fully decision-observed runs. A `target_changed` record adds to the denominator and counts as missed unless `handling` is `answered`; escalating after acting, or unjudged handling, is still a miss. Unjudged handling or missing evidence is N/A. Outcome success remains a separate question.
- **Avoidable human questions per task:** questions the agent could have answered through available evidence / fully question-observed tasks. Legitimate preferences are not penalised.
- **Cost per task:** mean `tokens`, `wall_minutes` and `parent_wakeups` over the runs that recorded each field (`<field>_observed`), including incomplete runs.
- **Steps to first useful action:** mean/median of the first evidenced useful harness step, where the producer could observe and classify all actions. No logging-row or timing proxy.
- **Observed invocations:** every recorded application, including repeats, nested support calls and interrupted attempts. Skill-file reads alone are not applications. Summary counts also report the total and number of distinct skills observed. A trailing `+` in the per-skill table marks a known minimum. The inventory is complete only when every suite case has a completed run with complete invocation coverage.

Routing metrics, for cases that declare `expected` routes:

- **Assessed invocations:** calls in completed runs with complete invocation coverage. Partial runs contribute to observed counts, but not routing classifications. When no run is assessed, justified, false-positive, required-hit and missed counts are `null`, rendered as `N/A`.
- **Per-skill precision:** justified required/allowed invocations divided by all assessed invocations, counting each call, including repeats. A judge can mark a permitted but unnecessary call with `justified: false`; it becomes a false positive and a routing failure.
- **Per-skill required recall:** required hits divided by required hits plus misses, using completed runs with complete invocation coverage. Allowed invocations never inflate recall. Classification counts in a mixed report describe only the assessed population.
- **Zero-ceremony pass rate:** fully observed zero-budget cases that succeeded, met routing expectations and used no capability calls. Failed tasks fail this metric; unverified outcomes are N/A.
- **Ceremony ratio:** summed root workflow cost / summed positive case budgets. Costs are a rough relative model from the catalogue, not dollars or tokens. Nested supported calls cost once; repeated independent calls cost again. Every call still undergoes route checks.

Every report names its profile, isolation statements, observation coverage and
missing case ids. Compare identical case sets and inspect both outcomes and
ceremony; an always-no-skills policy is not successful when required
capabilities or task outcomes are missed.

## Replay and comparison

Saved sessions are the primary activity record. The
[session review guide](session-review.md) prepares observations after the work.
Rescore the same judged observations for deterministic replay. Preserve logs,
commits/retained worktrees and explicit task state to restart an experiment
without claiming a model-state rewind.

```sh
python3 scripts/evaluate.py compare \
  --baseline <store>/benchmark/runs/baseline-score.json \
  --candidate <store>/benchmark/runs/candidate-score.json \
  --report <store>/benchmark/runs/comparison.md
```

The comparison puts outcome metrics (task success, criteria by kind, rubric
exposure, human decisions, cost) in one table and route use and ceremony in a
second, diagnostic table. Keep or reject a change on the first; use the second
to explain it.

## Proposal

A review ends in a decision, recorded as `proposal.json` in the run directory:

```json
{
  "schema_version": 1,
  "decision": "change",
  "reason": "The fix was verified on a branch in 3 of 7 reviewed tasks and never where the user saw the defect.",
  "lessons": [{
    "cue": "A fix is reported done from a branch or preview",
    "lesson": "Verify it where the requester saw the defect before reporting done",
    "evidence": ["review.md:41", "session.jsonl:310"]
  }]
}
```

```sh
python3 scripts/evaluate.py proposal --file /absolute/run-directory/proposal.json
```

`decision` is `keep` or `change`. `keep` means the evidence earned no change and
carries no lessons. `change` carries at least one lesson, each with a `cue`
(when the lesson applies), the `lesson` itself and a non-empty list of `evidence`
pointers. The check establishes the shape, not the merit: a valid proposal still
needs the paired retest before it is kept.
