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

Cases drafted from real sessions also carry `status` (`candidate`, `active` or
`retired`, the last with `retired_reason`), `origin` (the session the case came
from) and `split` (`train` or `held-out`); see [intake](intake.md#case-status-origin-and-split).
When any case uses them, `validate` prints a `Status:` line counting each status
and split. It refuses a suite with held-out cases inside a Git working tree that
has a remote unless `--allow-public-held-out` is given. With `--report` (repeatable)
or `--ledger` it lists saturated cases, those that passed every usable run in at
least `--saturation-runs` runs (3 by default), and recommends retiring or hardening
them without changing anything.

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
agent names the eval skill, isolation failed: find where it is installed and
fix that before anything else. With the adapter's clean home, a skill installed
for your own user is out of reach; with `--keep-home` it is not, and the
workspace check cannot see it. Naming the variant's own skills is expected and shows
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
             --workspace-root /path/to/a/neutral/directory --skill /path/to/variant/skill-name
             --timeout 1700 -- --sandbox workspace-write'
```

- **Fixture.** A prepared project, copied fresh for each case. The order is:
  the request's `fixture` (the absolute path the runner sends for a case that
  declares one), then the case's `context.fixture` (older suites), then
  `--fixture`. It must be an existing directory. A variant
  that installs at project level is already in the fixture; one that installs at
  user level goes in with `--skill`.
- **Clean home.** Every run gets a new, empty home directory,
  `<home-root>/home-<random hex>`. `HOME` points at it and the host's
  configuration variable points inside it (see the host table), so your own
  instructions, memory, settings, installed skills and earlier sessions are out of
  the agent's reach. `--home-root` chooses the parent; the default is
  `$XDG_CACHE_HOME/agent-homes`, else `~/.cache/agent-homes`, so that it is not
  under the system temporary directory (see Codex below). The home is never inside the workspace, and its path obeys the same
  revealing-word rule. `HOME` moves, not only the configuration variable, because
  Codex reads `$HOME/.agents/skills` whatever `CODEX_HOME` says, and Copilot CLI
  reads it while `COPILOT_HOME` is `$HOME/.copilot`.
  What a clean home does not remove: the skills a host bundles with itself (see
  Evidence), system-wide configuration outside any home, and files the agent can
  still open by absolute path. It is not a sandbox: that is a host argument.
- **Skills.** `--skill <directory>`, repeatable, copies a skill directory (one
  that holds `SKILL.md`) into the clean home's user-level skill location, under its
  directory name. With no `--skill` and nothing in the fixture, the run is the
  no-skill arm. `capture.skills` lists each one's name, source, installed path and
  tree digest.
- **Environment.** The host CLI is not given your environment. It gets, when
  set: `PATH`, `LANG`, `LANGUAGE`, `LC_*`, `TERM`, `TZ`, `TMPDIR`, `TEMP`, `TMP`,
  `USER`, `LOGNAME`, `SHELL`, the proxy variables (`HTTPS_PROXY`, `HTTP_PROXY`,
  `NO_PROXY`, `ALL_PROXY`, and their lower-case forms), `SSL_CERT_FILE`,
  `SSL_CERT_DIR`, `NODE_EXTRA_CA_CERTS`, and the host's own login variables from
  the table. `--pass-env NAME`, repeatable, adds one more; naming a variable that
  is not set stops the run. `capture.environment` lists the names given, never a
  value. An agent can read every variable its host is given: pass no token you
  would not hand the agent. The host's standard input is empty.
- **Authentication.** A clean home holds no login, so the host must be able to
  authenticate from a variable:

  | Host | You supply |
  |---|---|
  | Claude Code | `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN` or `CLAUDE_CODE_OAUTH_TOKEN` (the long-lived token `claude setup-token` prints) in the adapter's environment. A cloud provider login needs its variables named with `--pass-env`. |
  | Codex | `CODEX_API_KEY` in the environment. For a ChatGPT login, `--credential-file ~/.codex/auth.json`: the file is copied into the clean home for the run and deleted before the home is kept. A model provider you configure after `--` needs its key variable named with `--pass-env`. |
  | Copilot CLI | `COPILOT_GITHUB_TOKEN` in the environment. `GH_TOKEN` and `GITHUB_TOKEN` also authenticate it but are not passed unless you name them: they usually open more than Copilot. Its own-model variables (`COPILOT_PROVIDER_BASE_URL`, `COPILOT_MODEL`, `COPILOT_OFFLINE`) need `--pass-env` too. |

  `--credential-file` takes Codex's `auth.json` and nothing else; a whole home is
  never copied. Codex may rewrite the copy when it renews the login, and the
  renewed copy is deleted with it, so your own file can then be stale: prefer the
  variable.
- **Keeping your own home.** `--keep-home` runs with your `HOME` and host
  configuration instead. The environment list still applies; `--skill` and
  `--credential-file` are refused, because nothing is written into your home.
  `capture.home.mode` is `kept` and the capture carries a gap saying what was in
  reach. Say so in `--isolation`. Otherwise `capture.home` gives `mode: clean`,
  `ran_as` (the path the session's records name), `path` and `config` (where the
  home and its configuration directory are now) and `variable`.
- **Refusals.** It stops, creating nothing, when: the fixture or a `--skill`
  directory holds a JSON/YAML file with outcome criteria (a rubric is never put
  in front of the agent, and no option allows it); the fixture holds an
  `agent-eval` skill; a `--skill` directory is or contains the `agent-eval` skill
  and `--allow-eval-skill` is not given (with it the skill is installed and the
  capture carries a gap: this is for measuring the eval skill itself); a `--skill`
  directory has no `SKILL.md`, or two share a directory name; `--credential-file`
  names anything but the host's listed file; `--pass-env` names an unset variable;
  or a path carries a revealing word.
- **Neutral paths.** An agent reads its working directory and its home, so
  neither path may say that this is a measurement or which variant it is. The
  agent works in `<workspace-root>/work-<random hex>`, by default under the system
  temporary directory; `--workspace-root` chooses another parent. The adapter
  stops when a resolved path contains `eval`, `test`, `judge`,
  `rubric`, `score`, `benchmark`, `experiment`, `candidate` or `baseline`, in any
  case and inside longer words (`latest` contains `test`).
  `--allow-revealing-path` runs anyway and records the words as a capture gap;
  say so in `--isolation`. Only the paths are checked: file names inside the
  fixture, skill names, the prompt and the variables you pass are yours to keep
  neutral.
- **Codex needs a home outside the system temporary directory.** With its home
  under that directory, Codex warns and does not put its helper commands
  (`apply_patch`) on the agent's `PATH`. The default home root avoids it; a
  `--home-root` under that directory is recorded as a capture gap.
- **Kept for the judge.** When the run ends, however it ends, the workspace moves
  to `<artifacts>/<hash>/workspace` and the clean home to `<artifacts>/<hash>/home`.
  `capture.workspace` is where the files now are; `capture.ran_in` is the path the
  session's own records name. The hash stands for the case id, which can name the
  expected answer. A kept home can hold what the host wrote about you (Claude Code
  writes an account and a machine identifier): keep the artifacts private.
  After the review is scored, `store.py cleanup` lists these captures (workspace,
  home, session copies, stdout and stderr) for the owner to remove;
  `observation.json` stays.
- **What ran.** `capture.host_version` is the first line of `<bin> --version`,
  or null when the CLI does not answer. `capture.fixture_sha256` is a SHA-256
  over the copied tree (sorted relative paths, file bytes, symlink targets), taken
  before the agent starts: equal digests show two runs began from the same files.
- **Cost.** `cost.wall_minutes` is the adapter's own clock around the host
  process, start-up included. `cost.tokens` is the count the captured session
  records, as [session-review.md](session-review.md#tokens-and-time) defines it,
  and is absent when the session records none. `capture.usage` keeps the detail:
  the token fields, `working_minutes` from the session's timestamps, the host's own
  totals in its own units under `reported`, and notes. `wall_minutes` here and the
  working time `session.py` derives measure different things; compare like with
  like.
- **Repeats.** When the request carries `"attempt": n`, the observation echoes
  `attempt` and that attempt's artifacts go to `<artifacts>/<hash>-<n>/`.
- **Unusable runs.** When the host CLI times out or cannot be launched, the
  adapter still writes its observation, marked `unusable`: `timeout` or
  `adapter_error`. A non-zero host exit is a capture gap for the judge, not
  unusable: it may be the agent's own failure. Every observation says how the
  host process ended in `capture.host_exit`: `status` (its exit status, null when
  it did not end by itself), `timed_out` and `launched` (false when it never
  started). A refusal writes no observation: the adapter prints the reason and
  exits 2.
- **Host arguments.** Everything after `--` goes to the host CLI unchanged.
  Permissions, sandbox and model are the operator's choice; the adapter adds none,
  so without them a headless agent may be unable to edit files.

| Host | Invocation | Configuration home | `--skill` installs to | Session captured |
|---|---|---|---|---|
| Claude Code | `claude -p <prompt> --output-format json --session-id <uuid>` | `CLAUDE_CONFIG_DIR=<home>/.claude` | `<home>/.claude/skills/<name>` | The saved transcript `<config>/projects/<slug>/<uuid>.jsonl` and its subagent transcripts, read as `claude`. It is found by session id, wherever the agent worked. None found is a gap and no session. |
| Codex | `codex exec --json --skip-git-repo-check <prompt>` | `CODEX_HOME=<home>/.codex` | `<home>/.agents/skills/<name>` | Stdout, read as `exec`. The saved rollout `<config>/sessions/**/rollout-*-<thread id>.jsonl`, when found by the thread id the stream opens with, is copied to `rollout.jsonl` (`capture.saved_session`, read as `rollout`) and is what tokens and working time are taken from. |
| Copilot CLI | `copilot -p <prompt> --output-format json --session-id <uuid>` | `COPILOT_HOME=<home>/.copilot` | `<home>/.copilot/skills/<name>` | The saved event log `<config>/session-state/<uuid>/events.jsonl`, else the same records from stdout, read as `copilot`. Records in neither is a gap and no session. Only the saved log carries token counts. |

With `--keep-home`, `<config>` is the host's variable in your environment, else
its default under your home.

#### Evidence

Three kinds, kept apart. All runs were in December 2026.

**Documented by the vendor.** The invocation flags (each CLI's `--help`: Claude
Code 2.1.347, codex-cli 0.177.1, Copilot CLI 1.0.125). The configuration
variables `CLAUDE_CONFIG_DIR`, `CODEX_HOME` and `COPILOT_HOME`, and the user-level
skill locations. The login variables in the authentication table. Codex's
`auth.json` is the file-stored login the CLI names under `CODEX_HOME`; the vendor
page on copying it could not be re-read for this work. No login variable or file
was exercised here.

**Observed with a stand-in model.** The real CLI, run through this adapter with a
clean home and the environment list, against a local endpoint answering in place
of a model, with no route to the network and no credentials:

- Codex (codex-cli 0.177.1). A skill given with `--skill` was listed in the
  request sent to the model and absent without it. By default the listing gives
  each skill's **name and file path, no description**; `--disable
  omit_skill_descriptions` after `--` adds descriptions. A skill body is not sent.
  A new home still lists the skills Codex bundles (`imagegen`, `openai-docs`,
  `skill-creator`, `skill-installer`), so the no-skill arm on Codex has those.
  Codex read user skills from `$HOME/.agents/skills` and from `$CODEX_HOME/skills`.
  The saved rollout was found by thread id and `session.py` read both it and the
  stream without warnings; tokens and working time came from the rollout. The
  temporary-directory behaviour above was seen here.
- Copilot CLI (1.0.125, in its documented offline mode). A skill given with
  `--skill` was listed in the system message with its **name, description and
  location**, and absent without it; the body is not sent. One built-in skill
  (`customize-cloud-agent`) is listed in a new home. The saved event log carried
  per-call usage records and `session.py` read it without gaps.

**Observed with a hosted model.** Claude Code 2.1.347, three short runs through
this adapter with a clean home, the environment list and a neutral workspace:
with no `--skill` the agent listed only Claude Code's built-in skills, and
user-level skills installed for the operator did not appear; with `--skill` the
skill was listed, and its name and description (not its body) were in the
transcript's skill listing; asked for work the skill covers, the agent called the
`Skill` tool for it and followed the body. In all three the tokens summed from
the transcript equalled the total Claude Code printed. The machine these ran on
authenticates Claude Code outside both the environment and the home, so the login
variables in the table were not what authenticated them.

**Not observed.** A hosted-model run on Codex or Copilot CLI. Any login variable
or `--credential-file` authenticating a real account from a clean home. A run
that spawned sub-agents, on any host. Windows.

The clean home, the environment list, the skill installs, every refusal, the
fixture precedence, the neutral paths, the version and fixture digest, the
attempt directories, the `unusable` marks and the cost fields are tested against
stand-in executables and synthetic records. Session locations and record shapes
are what was observed, not a promised host interface: check a host's current
`--help` when a run fails to start.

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

`started_at` (ISO 8601) is when the run began: the adapter records the launch
time as `capture.started_at`, and `session.py` sets `started_at` from the
earliest record of the task's own sessions. `captured_at` is when a capture was
taken. Both are optional, and `compare --proposal` reads them to check that a
proposal was registered before the run.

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
  shows the host ended by itself: neither is marked `unusable`, and
  `capture.host_exit` says the host was launched and did not time out (a capture
  without `host_exit`, from an older adapter, must list no gap saying the host
  timed out or could not be launched). A non-zero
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
that there is none. This section applies no adoption threshold or noise floor:
those come from a [noise baseline](#noise-floor) and a
[decision rule](#decision-rule).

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

### Noise floor

A difference means something only when it is larger than the difference between
two runs of the baseline itself. Run the baseline again on the same cases, score
it against the same suite, and pass it as the noise baseline:

```sh
python3 scripts/evaluate.py compare \
  --baseline <runs>/baseline-score.json --candidate <runs>/candidate-score.json \
  --noise-baseline <runs>/baseline-again-score.json \
  --report <runs>/comparison.md --json <runs>/comparison.json
```

`compare` pairs the second run with the baseline exactly as it pairs the
candidate (an A/A comparison) and derives, per term, a floor:

- **Floor = |mean A/A difference| + the half-width of its 95% Student t
  interval**, over the A/A paired cases: the largest mean difference two runs
  of the baseline could plausibly show. It is read on the same population as the
  candidate's difference: every paired case for task outcome, the cases whose
  outcome is level for wall minutes and tokens. The t multiplier is large at
  small n, so the floor is wide where the evidence is thin.
- **No outcome moved.** When no case's outcome differs between the two baseline
  runs there is no spread to measure, and a few cases cannot show that outcomes
  never move. The outcome floor is then computed as if one case had moved by a
  whole pass, and `allowance` says so. Time and tokens get no such allowance;
  identical figures give a floor equal to the mean gap.
- **Too thin.** A floor resting on fewer than 8 paired cases (or the decision
  rule's `min_paired_cases`) is reported as too thin to use and is not applied.
- **Same suite, same cases.** A noise baseline scored against another suite or
  covering other cases is refused, and so is the baseline report itself.

The report gains a **Noise floor** section: each term's candidate difference, its
floor, the A/A paired cases and runs it rests on, and whether the difference is
`higher`, `lower` or `within` the floor. `--json` gains `noise_floor`:

```json
{
  "schema_version": 1, "suite_sha256": "…", "minimum_paired_cases": 8, "cases_compared": 12,
  "terms": {
    "task_outcome": {"paired_cases": 12, "runs": 24, "mean_difference": 0, "half_width": 0.19, "floor": 0.27,
                     "allowance": "no case moved, so …", "usable": true, "reading": "Floor 0.270: …"},
    "wall_minutes": {"…": "the same keys"},
    "tokens": {"…": "the same keys"}
  }
}
```

The floor is a reading aid until a pre-registered rule uses it; on its own it
decides nothing.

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

A proposal drafted by an agent comes from `propose.py collect`, which has already
checked it with `proposal`; see [proposer](proposer.md).

### Decision rule

`decision_rule` is the structured form of a retest, optional on a `change` and
refused on a `keep`. Code evaluates it; `retest` remains prose for the reader.

```json
"decision_rule": {
  "skill": "verify-fix",
  "surface": "body",
  "held_out": ["fix-queue", "fix-cache", "…"],
  "roles": "change",
  "min_paired_cases": 8,
  "noise_baseline_required": true,
  "headroom": 0.95,
  "gates": ["task_outcome", "wall_minutes", "tokens"]
}
```

`skill` and `surface` (for example `description`, `body` or `presence`) name what
the experiment changes, for the ledger. `held_out` lists the case ids the rule
decides on, or `"all"`. The other keys are optional and default to the values
shown. `gates` lists distinct terms in the order they are read, `task_outcome`
first when present.

The rule, read by `compare --proposal`:

1. **Undecidable** comes first. The verdict is `undecidable`, never `adopt`, when
   a report lacks a suite fingerprint, a held-out case is missing from the
   reports or has no usable outcome on both sides, the rule requires a noise
   baseline and none was given, or a term the reading reaches has fewer paired
   cases than `min_paired_cases` or a floor too thin to use. Reports scored
   against different suites are refused outright, as always.
2. **A regressed case keeps the incumbent.** Any compared case, held out or not,
   whose outcome is lower under the candidate gives `keep`, with gate
   `regression`, whatever the mean did. Nothing offsets it.
3. **Task outcome** on the held-out cases adopts when its mean difference is
   above its floor. When the incumbent's task success on those cases is at or
   above `headroom`, this gate is skipped: an incumbent near the ceiling cannot
   show a gain.
4. **Wall minutes**, read on the held-out cases whose outcome is level, adopts
   when it falls below minus its floor. Rising above its floor ends the reading
   with `keep`: no later term can offset a slower run.
5. **Tokens**, the same way, reached only when wall minutes stayed within its
   floor.
6. Anything else is `keep`, with gate `no gate`.

Without a noise baseline, allowed only when `noise_baseline_required` is false, a
term counts as beyond when the comparison's own test shows it (the sign test for
task outcome, the t interval for time and tokens), which is stricter at small n.

**External skills.** With `"roles": "external_skill"` the same rule asks whether a
skill earns its place: the incumbent is the harness without the skill and the
candidate the harness with it, so the baseline report is the without-skill run.
`adopt` reads "keep the skill" and `keep` reads "remove the skill"; the
`verdict` value and every gate are unchanged. Such a proposal is a `change`
whose `reason` says why the skill is on trial (for example the cost screen's
ranking); it needs no lessons, because it proposes no new instruction.

**Rules.** With `"roles": "rule"` the same rule asks whether one rule of a skill
earns its place: the incumbent is the skill without the rule, the candidate the
skill with it. `adopt` reads "keep the rule", `keep` reads "delete the rule", and
`undecidable` deletes nothing. The proposal carries `ablation`, naming the `file`,
the `selector` and the `sha256` of the removed text; other roles refuse it. The
ledger listing names the rule on trial. [ablate.py](../scripts/ablate.py) writes
the copy and the draft; see [ablation](ablation.md).

The ordered three-gate rule, the headroom stop and the default thresholds (8
paired cases, headroom 0.95, the floor formula) are the owner's choice, inferred
from published hill-climbing guides. They are not a published standard.

**Pre-registration is enforced.** Register the proposal before any candidate run;
registration records the SHA-256 of the proposal file's bytes in the
[ledger](#experiment-ledger):

```sh
python3 scripts/evaluate.py register --proposal <run>/proposal.json [--ledger <store>/ledger.jsonl]
python3 scripts/evaluate.py compare --baseline … --candidate … --noise-baseline … \
  --proposal <run>/proposal.json [--ledger …] [--skill-version <commit or tree digest>] \
  --report <run>/comparison.md --json <run>/comparison.json
```

`compare --proposal` refuses a proposal whose digest is not registered, and one
registered at or after the earliest time the candidate report records. It reads,
per candidate run, `started_at` (on the observation or its `capture`), else
`captured_at`, which follows the run; for a run with neither, the report's
`scored_at`, which `score` writes and which follows every run. The verdict's
`preregistration.status` is `verified` when every candidate run recorded its
start, `partly verified` when some time came from a capture or the scoring, and
`unverified` when the report records no time at all; `basis` says which times
were used. Editing the proposal changes its digest: register the new one and run
the candidate again.

`compare --proposal` prints the verdict, adds a **Decision** section to the
report, writes it to `--json` as `decision`, and appends it to the ledger:

```json
{
  "schema_version": 1,
  "verdict": "adopt",
  "action": "adopt the candidate",
  "gate": "wall_minutes",
  "reason": "Gate wall minutes adopts: wall minutes fell beyond its floor with outcome not lower.",
  "undecidable": [],
  "proposal_sha256": "…", "skill": "verify-fix", "surface": "body",
  "roles": {"name": "change", "incumbent": "the current version", "candidate": "the changed version"},
  "rule": {"…": "the decision rule with its defaults filled in"},
  "preregistration": {"status": "verified", "registered_at": "…", "earliest_candidate_time": "…",
                      "basis": "start times on 10 of 10 candidate runs", "counts": {"started_at": 10, "…": 0}},
  "suite_sha256": "…",
  "cases": {"held_out": "all", "decided_on": ["…"], "missing": [], "without_usable_outcome": []},
  "headroom": {"threshold": 0.95, "incumbent_task_success": 0.5, "incumbent_runs": 10, "reached": false},
  "regressed_cases": [],
  "terms": {"task_outcome": {"difference": 0, "paired_cases": 10, "floor": 0.326, "beyond": "within",
                             "basis": "noise floor", "evaluable": true, "not_evaluable": null},
            "wall_minutes": {"…": "the same keys"}, "tokens": {"…": "the same keys"}},
  "gates": [{"gate": "task_outcome", "result": "not met", "why": "task outcome is within its floor"},
            {"gate": "wall_minutes", "result": "adopt", "why": "wall minutes fell beyond its floor with outcome not lower"}],
  "noise_floor": {"…": "the floor on the decided cases, as above"},
  "hosts": {"baseline": ["codex 0.177.1"], "candidate": ["codex 0.177.1"]},
  "models": {"baseline": [], "candidate": []}
}
```

`verdict` is `adopt`, `keep` or `undecidable`; `action` is its reading under the
roles, or `no decision`. `gate` is the term that decided, `regression`, `no gate`,
or the term that could not be read. `gates` lists each gate reached with its
`result`: `adopt`, `not met`, `skipped` or `not evaluable`. Hosts and models are
those the reports' runs record (`capture.host` and `host_version`, `models`).

## Experiment ledger

An append-only JSON Lines file of what was tried and what was decided. The path
is `--ledger`, else `ledger.jsonl` in the profile's store
(`~/.agent/agent-eval/` without one). Each line is one entry with
`schema_version` 1 and a `type`:

- **`registration`**, written by `register`: `recorded_at`, `proposal_sha256`,
  the `proposal` path, `skill`, `surface`, `roles` and the full
  `decision_rule`. A digest registers once.
- **`verdict`**, written by `compare --proposal`: `recorded_at`, the free
  `skill_version` from `--skill-version` (null when not given), `reports` with
  the path and SHA-256 of the baseline, candidate and noise baseline, and every
  key of the verdict above.

Lines are only appended. A ledger that is not entirely such entries (a line that
is not JSON, an unknown type, a missing key, an unterminated last line, or a
verdict for a proposal not registered above it) is refused for reading and
appending alike, and never repaired.

```sh
python3 scripts/evaluate.py ledger [--ledger <store>/ledger.jsonl]
```

lists, per skill, each registered proposal with its surface, roles and the
verdicts recorded against it, so the owner can see what was tried, adopted, kept
and removed.

The weekly cycle ([schedule](schedule.md)) lists open proposals and the verdicts
since its last run, and writes unregistered `external_skill` draft proposals for
the skills an upstream lock change touched.
