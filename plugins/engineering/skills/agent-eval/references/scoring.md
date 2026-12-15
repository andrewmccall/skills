# Suites, observations and metrics

For a normal working session, start with [Evaluate real sessions](session-review.md).
It covers task state across sessions, public evidence extraction, task-specific
rubrics, judging and scoring; [improvement](improvement.md) covers what follows. `session.py` prepares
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
    "fixture": "fixtures/queue",
    "outcome_criteria": [
      {"id": "customer_retries_succeed", "kind": "intent", "severity": "critical",
       "check": ["python3", "{suite_dir}/checks/retries_succeed.py"]},
      {"id": "released_to_production", "kind": "destination"},
      "regression_test_added"
    ],
    "human_decisions": ["retry-limit"]
  }]
}
```

A case needs an `id`, a realistic `prompt` and `outcome_criteria`. An outcome
criterion is a name or `{"id", "kind": "intent|destination|proxy", "severity"?, "check"?}`
with severity `critical`, `major` or `minor`; names count as unclassified.
`human_decisions` names the decisions a human owns. `variants` adds prompts scored
as `<id>::<variant-id>`. `category` is optional: `task` (the default), `positive`,
`negative`, `boundary` or `composition`. `fixture` and `check` are optional.

### Fixtures and checks, for a case a machine can start and decide

`fixture` is the starting repository state the case needs: a directory, as a
path relative to the suite file. The runner sends its absolute path to the
adapter, which copies it for each run. A variant starts from its scenario's
fixture. Everything in a fixture reaches the agent, so `validate` and `run`
refuse one that contains the suite file, a link to it, or any file with the text
`outcome_criteria` in it, and name what they found. Declare the fixture once: a
case with both `fixture` and `context.fixture` is refused.

`check` on a criterion is a command whose exit status decides it, so that
criterion needs no judge. It is an argv list, run without a shell by
[`evaluate.py check`](#let-a-command-decide-a-criterion) after the run:

- **Placeholders.** `{suite_dir}` is the suite file's directory, `{workspace}`
  the run's captured workspace and `{fixture}` the case's fixture, each as an
  absolute path. Any other `{name}` is refused. `{fixture}` needs a case that
  declares one.
- **Where the grader lives.** Under `{suite_dir}`, outside every fixture, so the
  agent can neither read nor edit it. An argument that begins with `{suite_dir}`
  must name an existing file or directory that is not inside the case's fixture.
- **Contract.** The working directory is the workspace the agent left behind.
  Exit 0 passes the criterion; any other exit status fails it. A check that
  cannot start or does not finish in time decides nothing.
- **Order.** A case's checks run in the order its criteria are declared, in the
  workspace itself and not a copy. A check that writes there changes what later
  checks and the judge see: write checks that leave the workspace as they found
  it, or declare first the ones that must see it untouched.

Before trusting a check, run it by hand on the untouched fixture, where it should
fail, and on a known-good result, where it should pass. A grader that crashes
exits non-zero, which reads as the agent failing.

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

`validate` prints the case counts and the profile and catalogue in use. It
checks each `fixture` and each `check` as above. It also lints without failing: a
warning on stderr for each case that classifies its criteria by kind but has no
`intent` criterion, and one line counting the scenarios with no intent criterion
at all, unclassified names included. Destination and proxy criteria can all pass
while the requester's aim is missed. A case that declares checks but no fixture
gets a warning too, and a `Runnable:` line counts the scenarios with a fixture
and the criteria with a check.

## Observe a run

A harness adapter consumes one JSON object on stdin, with only `schema_version`,
`case_id`, `prompt`, optional repository `context`, `attempt` when cases are
repeated and `fixture`, an absolute directory path, when the case declares one.
No route expectations, budgets, category labels, outcome rubric or check commands
are passed to the agent. The adapter returns one observation JSON object on
stdout. It owns copying the fixture into an isolated workspace, the chosen
model/agent invocation and recording the session. For implementation tasks,
supply a real disposable repository fixture; a natural-language prompt alone is
not an executable application.

```sh
python3 scripts/evaluate.py --suite /path/to/suite.json run \
  --adapter 'python3 /path/to/adapter.py' --label candidate \
  --isolation 'eval skill not installed; suite outside the workspace; github.com blocked' \
  --output <store>/benchmark/runs/candidate.jsonl
```

The runner never uses a shell for the adapter command. `--attempts N` runs every
case N times and numbers each run's observation with `attempt`; above 1 the
request carries the number too, so the adapter can keep repeats apart. Failed
executions and per-case timeouts remain incomplete observations, marked
`unusable` with `timeout`, `adapter_error` (the adapter exited non-zero) or
`adapter_output` (it did not print JSON): they stay in the report and enter no
rate. Raw model output/stderr is not copied into reports. It refuses to overwrite
an existing run. Agent/model costs and execution permissions are those of the
external adapter.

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
- **Unusable runs.** When the host CLI times out or cannot be launched, the
  adapter still writes its observation, marked `unusable`: `timeout` or
  `adapter_error`. A non-zero host exit is a capture gap for the judge, not
  unusable: it may be the agent's own failure.
- **Host arguments.** Everything after `--` goes to the host CLI unchanged.
  Permissions, sandbox and model are the operator's choice; the adapter adds none,
  so without them a headless agent may be unable to edit files.

| Host | Invocation | Session captured | Evidence |
|---|---|---|---|
| Claude Code | `claude -p <prompt> --output-format json --session-id <uuid>` | The saved transcript `~/.claude/projects/<slug>/<uuid>.jsonl` and its subagent transcripts, read as `claude`. It is found by session id, wherever the agent worked. | Flags from `claude --help` (2.1.345). One live run in December 2026 captured a transcript that `session.py` read without gaps; that run predates the neutral workspace, which is tested against a stand-in executable only. |
| Codex | `codex exec --json --skip-git-repo-check <prompt>` | Stdout, read as `exec` | Flags from `codex exec --help` (codex-cli 0.177.1). Tested against a stand-in executable only: no live run. |
| Copilot CLI | `copilot -p <prompt> --output-format json --session-id <uuid>` | The saved event log `<COPILOT_HOME>/session-state/<uuid>/events.jsonl` (`--copilot-home`; default `$COPILOT_HOME`, else `~/.copilot`), else the same records from stdout, read as `copilot`. Records in neither is a gap and no session. | Documented: flags from `copilot --help`, the log location from `copilot help config` (1.0.125). Run in December 2026: through this adapter, the CLI in its documented offline mode against a stand-in model endpoint saved a log under the given id that `session.py` read without gaps, and without credentials it saved none and the adapter recorded the gap. No run with a hosted model. |

The transcript location and record shapes are what was observed, not a promised
host interface. Check a host's current `--help` when a run fails to start. The
neutral workspace, the revealing-path refusal, the version and fixture digest,
the attempt directories and the `unusable` marks are tested against stand-in
executables. The Copilot runs above went through them with the real CLI, but with
a stand-in endpoint answering in place of a model: no live agent run has
exercised them on any host.

## Observation

Criterion names are scenario-specific:

```json
{
  "case_id": "fix-queue",
  "attempt": 1,
  "label": "candidate",
  "provenance": "observed-agent:session-or-artifact-reference",
  "isolation": "eval skill not installed; suite outside the workspace",
  "models": ["model-name-and-version"],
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

`attempt` numbers repeated runs of one case: a positive integer, 1 when absent.
Each `case_id` and `attempt` pair is one run and may appear once. Every run is
its own row in the report and counts once in every rate, so a suite without
repeats scores as it always did. `models` is an optional list of the model names
the run used; the report prints them and a comparison checks them.

`unusable` marks a run that says nothing about the agent because something else
broke. It is a non-empty reason such as `infra_error`, `timeout` or
`judge_error`, and absent otherwise. Like an exposed run, an unusable run stays
in the report with a finding and enters no outcome, routing, question or decision
rate; cost and first-useful-step means still use what it recorded. The runner
sets it on its own failures: `timeout`, `adapter_error` (the adapter exited
non-zero) and `adapter_output` (the adapter did not print JSON). A run the agent
failed is not unusable: record its false outcomes.

`--strict` fails on missing observations, an exposed rubric, an unusable run,
routing/ceremony failures in cases that declare routes, incomplete outcome
success, avoidable questions, missed decisions or absent useful-action evidence.

### Let a command decide a criterion

```sh
python3 scripts/evaluate.py --suite /path/to/suite.json check \
  --observations <store>/benchmark/runs/candidate.jsonl \
  --output <store>/benchmark/runs/candidate-checked.jsonl
```

`check` runs each [declared check](#fixtures-and-checks-for-a-case-a-machine-can-start-and-decide)
against each run's workspace and writes the observations to a new JSONL file with
those criteria filled. The workspace is the observation's `capture.workspace`,
which the reference adapter records. An observation that names none, such as one
`session.py` prepared for a judge, takes it from `--captured`, the runner's
observations, matched on case, attempt and label.

When a check exits, `outcome.<criterion>` becomes `passed: true` for exit 0 and
`false` for anything else, with one evidence line that names the command, its
exit status and the file holding its output under `<output>.logs/`. Every other
field, and every criterion without a check, is left as it came, for the judge.
`check` does not set `complete` or coverage: those remain judgements, unless you
pass [`--mark-complete`](#let-a-check-call-a-run-complete). It records what it
did for each declared criterion:

```json
"checks": {
  "customer_retries_succeed": {
    "passed": true, "exit_status": 0, "reason": null,
    "command": ["python3", "/suites/checks/retries_succeed.py"],
    "log": "/store/benchmark/runs/candidate-checked.jsonl.logs/001-fix-queue/1-customer_retries_succeed.log"
  }
}
```

`passed` is null and `reason` says why when the check decided nothing; the
criterion then stays as it was:

- **No workspace.** The observation names none, or it is not a directory. No
  check runs for that run.
- **Did not finish or start.** A timeout (`--timeout`, 300 seconds for each
  check by default), a command that is not found, or a check file or fixture
  that is missing.
- **Already judged.** A criterion a judge decided is kept. `--replace-judged`
  lets the check decide it and records the verdict it replaced as
  `replaced_judgement`. A verdict an earlier `check` wrote is renewed without
  the flag; when this pass cannot renew it, the earlier record and verdict stay
  and `not_renewed` on the record says why.

Runs marked `unusable` or judged exposed are written as they came, unchecked.
`check` refuses to overwrite its output file or logs directory.

#### Let a check call a run complete

A run enters task success only when it is `complete`, which is a judge's call.
`--mark-complete` lets `check` make it for a run that needs no judge for its
outcome. It sets `complete: true` only when all of these hold:

- the run has a `capture`, its own or the matching `--captured` record's, that
  shows the host ended by itself: neither is marked `unusable`, and the capture
  lists no gap saying the host timed out or could not be launched. A non-zero
  host exit does not refuse: that may be the agent's own failure;
- a check decided every outcome criterion of the case, in this pass or an
  earlier one whose verdict still stands. One criterion without a check, left
  undecided or decided by a judge keeps the run incomplete;
- the run is not judged exposed.

It then records `"completeness": {"set_by": "check", "reason": "…"}` on the
observation, and the report marks the run `complete set by check`. Coverage is
not touched: the outcome needs none to count, and routing, questions, decisions
and useful steps stay unobserved until a judge covers them, so `--strict` still
fails such a run. A run already complete is a judge's call and is left alone.
The command prints how many runs it marked and, for each it did not, why.
Without the flag nothing about completeness changes.

Blind judging works on the criteria left. Without
[judge probes](session-review.md#probe-the-judge) either order works. With
probes, judge first and run `check --replace-judged --captured …` on the restored
observations: `blind.py` refuses a control or duplicate that reaches it partly
judged, and a planted pass counts only when every criterion is judged.

**What a check can reach.** The command comes from the suite; the files it runs
against, and often runs, were written by an agent. `check` therefore:

- uses no shell, and a timeout that stops the check's whole process group;
- gives the check a new environment: a cleaned `PATH`, an empty temporary
  `HOME`, and locale and temporary-directory settings. No token in the caller's
  environment reaches it. `--pass-env NAME` passes one variable through,
  `HOME` included, when a check needs it;
- looks a bare command name up on that `PATH` only, from which empty, relative
  and in-workspace entries are removed. A program the agent left in the
  workspace runs only when the suite names it by path, such as `./gradlew`.

This is not a sandbox. A check has the operator's file and network access. One
that runs the project's own tests or build runs the agent's code. A tool that
reads configuration from the workspace, such as Git or a package manager, obeys
what the agent wrote there. Checks run in place, so one can change what the next
check or the judge sees, and their output is not capped. Run checks on untrusted
runs in a container or a throwaway account.

## Metrics

- **Task success:** evidenced success on all scenario criteria, among complete outcome-observed runs. Report coverage alongside it. With repeated attempts it is the share of runs, not of cases: `observed_runs` counts runs, `observed_cases` distinct cases, and missing observations are listed per case.
- **Task success interval:** `task_success_ci95_low` and `task_success_ci95_high` are the 95% Wilson score interval for task success over those same runs, N/A when no outcome was observed. It shows how little a small run count settles: 5 passes of 5 spans 0.57 to 1. It treats runs as independent, so repeats of one case make it narrower than the evidence supports. A single score carries no significance test; a [comparison](#replay-and-comparison) reads paired differences per case.
- **Outcome complete set by check:** `outcome_complete_set_by_check` counts the outcome-observed runs that [`check --mark-complete`](#let-a-check-call-a-run-complete), not a judge, called complete; each such row has `complete_set_by: "check"`.
- **Unusable runs:** `unusable_runs` counts runs marked `unusable`. They enter no rate, so a high count means the run measured the infrastructure.
- **Criterion pass rate:** evidenced passes / judged criteria in complete runs, overall and per kind (`criterion_pass_rate_intent`, `_destination`, `_proxy`). Unjudged criteria are excluded and counted in `criteria_judged`. Case findings name failed criteria with kind and severity.
- **Criteria decided by a check or a judge:** `criteria_decided_by_check` and `criteria_decided_by_judge` split `criteria_judged` by who decided each criterion: a [declared check](#let-a-command-decide-a-criterion) or a judge. Each run's row carries the same two counts for its own criteria, and each criterion its `decided_by` (`check`, `judge` or null when unjudged). A criterion is the check's while the verdict the check recorded stands; one changed afterwards is the judge's.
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

Every report names its profile, the suite's fingerprint, isolation statements,
the models recorded, observation coverage and missing case ids. `score --json`
stores the fingerprint as `suite_sha256`, the SHA-256 of the suite file's bytes.
Compare identical case sets and inspect both outcomes and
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
  --report <store>/benchmark/runs/comparison.md \
  --json <store>/benchmark/runs/comparison.json
```

The comparison puts outcome metrics (task success and its interval, unusable
runs, criteria by kind, rubric exposure, human decisions, cost) in one table and
route use and ceremony in a second, diagnostic table. Keep or reject a change on
the first; use the second to explain it.

Both reports must cover the same cases and be scored against one suite. `compare`
refuses two reports whose `suite_sha256` differ: rescore both against one suite.
A report from an older scorer has no fingerprint; it is compared, and the report
says the suite is unconfirmed.

Around the tables the report shows what the summary deltas hide:

- **Comparability** comes first. It warns, without refusing, when the sides
  differ in profile, in their isolation statements or in their recorded models,
  and says so when a side recorded no models. Each is another explanation for a
  delta.
- **No headroom** follows the outcomes table when the baseline's task success is
  exactly 1 or 0. A perfect baseline cannot show an improvement and a zero one
  cannot show a regression.
- **Cases that moved** lists each case whose task outcome differs, as passes /
  usable runs per side, with a count of cases that improved, regressed or had a
  usable outcome on one side only. Cases with the same result are not listed.
- **Paired differences** gives, for each term in the order it is read (task
  outcome, then `wall_minutes`, then `tokens`), the paired cases, the mean and
  median difference and how many cases went down, up and stayed level, then
  lists the cases. See below.
- **Criteria that did not discriminate** names each criterion that passed in
  every judged run on both sides. Such a criterion cannot credit a change.

One run per case cannot separate a change from run-to-run variation. Repeat with
`run --attempts K`: each case runs K times, each observation carries its
`attempt`, and the adapter request gains `"attempt": n` only when K is above 1.

### Paired differences

Each case is one pair. A side's figure for a case is the mean over that side's
usable runs of it: complete, judged, neither exposed nor unusable. The difference
is candidate minus baseline. Repeats are averaged within their case and never
paired with each other, so the case is the unit of evidence.

- **Task outcome** is each side's pass share for the case. It is read by an
  exact two-sided sign test over the cases that moved; fewer than six cases
  moving the same way cannot reach 0.05.
- **Wall minutes and tokens** carry a 95% Student t interval on the mean paired
  difference, with one fewer degrees of freedom than paired cases. A difference
  whose interval spans zero is reported as not shown. One paired case, or
  differences with no spread, give no interval and are not shown either. The
  interval takes the differences as roughly normal, which one long run can
  break: read the median and the counts beside it.
- **Outcomes decide.** Time and tokens are read only where outcomes are level
  and never offset a lost outcome. Each has two rows: the cases whose outcome
  was the same on both sides, which is the row to read, and all paired cases,
  for context. A case that fails fast is quicker and is not a saving.
- **Excluded cases.** A case with no usable run that recorded the field on
  either side is excluded from that term and counted.

"Not shown" means this comparison could not tell the difference from zero, not
that there is none. No adoption threshold or noise floor is applied: the
comparison reports, and the decision stays with the reader.

`--json` writes the same figures in a stable shape:

```json
{
  "schema_version": 1,
  "suite_sha256": "…",
  "order": ["task_outcome", "wall_minutes", "tokens"],
  "confidence": 0.95,
  "cases_compared": 12,
  "task_success_rate": {"baseline": 0.75, "candidate": 0.833},
  "terms": {
    "task_outcome": {
      "excluded_cases": 0, "paired_cases": 12, "mean_difference": 0.083, "median_difference": 0,
      "down": 1, "up": 2, "level": 9, "sign_test_p": 1.0, "shown": false, "reading": "Not shown: …"
    },
    "wall_minutes": {
      "excluded_cases": 1, "outcome_differs_cases": 3,
      "where_outcomes_level": {
        "paired_cases": 8, "mean_difference": -2.1, "median_difference": -1.8, "down": 6, "up": 2, "level": 0,
        "interval95": [-3.9, -0.3], "shown": true, "reading": "Shown lower: …"
      },
      "all_paired_cases": {"paired_cases": 11, "…": "the same keys"}
    },
    "tokens": {"…": "the same keys as wall_minutes"}
  },
  "cases": [{
    "id": "fix-queue",
    "task_outcome": {"baseline": {"passes": 1, "runs": 3, "rate": 0.333},
                     "candidate": {"passes": 3, "runs": 3, "rate": 1.0}, "difference": 0.667},
    "wall_minutes": {"baseline": {"mean": 41.0, "runs": 3}, "candidate": {"mean": 38.5, "runs": 3}, "difference": -2.5},
    "tokens": {"baseline": {"mean": null, "runs": 0}, "candidate": {"mean": 790000, "runs": 3}, "difference": null}
  }]
}
```

`down`, `up` and `level` count cases by the sign of their difference: for task
outcome up is an improvement, for time and tokens down is. `excluded_cases`
counts the cases a term could not pair, `outcome_differs_cases` the paired cases
left out of `where_outcomes_level`. `runs` is the usable runs behind a figure.
`interval95` is null when there is no interval, and `suite_sha256` is null unless
both reports recorded the same fingerprint. A report from an older scorer still
compares; a term it cannot supply has no paired cases.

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
  }],
  "retest": {
    "threshold": "Verified where the defect was seen in at least 5 of 7 paired cases, with no intent criterion lost",
    "if_better": "Keep the lesson",
    "if_same": "Revert it",
    "if_worse": "Revert it and keep the regression case"
  }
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

`retest` is optional on a `change` and refused on a `keep`. Write it before the
retest runs: the `threshold` the candidate must clear, and the action for each
result, `if_better`, `if_same` and `if_worse`, all four as non-empty text. A
retest whose three actions are the same text is refused: if every result leads to
the same action, the retest decides nothing.
