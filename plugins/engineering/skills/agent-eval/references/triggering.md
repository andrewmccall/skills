# Triggering and skill cost

A skill earns its place in three separate measurements: whether the host loads
it on the prompts it is meant for (triggering), what it does to the outcome when
loaded (lift over no skill), and what it costs (tokens and time per run, plus the
listing entry every session carries). [trigger.py](../scripts/trigger.py) covers
the first and the cheap half of the third. Lift needs the with/without
comparison in [improvement.md](improvement.md); neither command here says
whether a skill helps.

- `trigger.py probe` measures triggering for one skill on one host.
- `trigger.py screen` ranks a set of skills by what their listing entries cost
  and, given saved sessions, by how often each was applied. Run it first: it is
  free, and it picks which skills deserve a probe and an ablation.

Both are standard-library Python and call no model themselves. The probe
launches the host CLI through [adapter.py](../scripts/adapter.py), so each run
costs what a short session on that host costs.

## Write a query file

The owner writes it; the probe never generates or edits one. JSON (a list, or an
object whose only key is `queries`) or JSON Lines, one object per query:

```json
[
  {"id": "rows-ledger", "query": "Make me a harvest ledger: row A 3 kg, row B 5 kg.", "should_trigger": true, "split": "train"},
  {"id": "rows-total", "query": "North row 12 kg, south 9 kg. Tabulate that with a total.", "should_trigger": true, "split": "held-out"},
  {"id": "orchard-poem", "query": "Write a two-line poem about an orchard at harvest time.", "should_trigger": false, "split": "train"},
  {"id": "kg-to-lb", "query": "How many pounds is 12 kilograms?", "should_trigger": false, "split": "held-out"}
]
```

| Field | Required | Meaning |
|---|---|---|
| `query` | yes | The prompt, sent to the host unchanged. |
| `should_trigger` | yes | `true` when a good description makes the host load the skill; `false` when it should not. |
| `id` | no | A stable name; `q1`, `q2`, ... by position otherwise. Unique. |
| `split` | no | `train` or `held-out`. Queries without one are reported as `unsplit`. |
| `note` | no | Your reason for the label. Not sent anywhere. |

Any other key, a repeated id, a repeated query (compared case- and
space-insensitively) or a file with only one class is refused.

- **Both classes.** Should-trigger queries measure recall; should-not-trigger
  queries measure false triggers. A description can score full recall by being
  broad enough to fire on everything, which only the second class shows.
- **Near misses, not strangers.** A should-not-trigger query shares vocabulary
  or a domain with the skill but needs something else: weights but no ledger, an
  orchard but no table. "What is the capital of Australia?" teaches nothing about
  a ledger skill. Anthropic's skill-creator asks for 8 to 10 of each, realistic
  and detailed; OpenAI's method uses 10 to 20 prompts in all, including at least
  one negative control.
- **Realistic phrasing.** Write prompts as the user writes them, with context and
  noise. A host consults skills for tasks it cannot do easily alone, so a terse
  one-step prompt can fail to trigger even when the description matches.
- **A held-out split.** When the result will steer a description change, mark a
  third or more of each class `held-out` before the first run, and let whoever
  proposes the change see only the train queries' text and the held-out scores.
  The report holds every query's text: do not hand it to the proposer.
- **Explicit invocation.** A query that names the skill (`/name` on Claude Code
  or Copilot CLI, `$name` on Codex) tests the slash command, not the
  description. Claude Code shows a `/name` command and the probe counts it;
  Codex injects a `$name` skill without a command the probe can see, so on Codex
  those runs read as not triggered. Keep explicit queries out of a description
  measurement.
- **Never where the agent can read it.** The probe refuses a query file inside
  the skill, a sibling skill or the fixture, and refuses any of those that holds
  a file reading as a query file (JSON or YAML with `should_trigger`). It also
  applies the adapter's refusals: no rubric and no eval skill in what is
  installed.

## Run the probe

```sh
python3 scripts/trigger.py probe --skill /path/to/skill-name --host claude-code \
  --queries /private/path/queries.json --artifacts /private/path/probe-1 \
  --output /private/path/probe-1.json --runs 3 --timeout 300 -- --max-budget-usd 0.30
```

Each query runs `--runs` times (default 3) as its own adapter run: a new
workspace, a new clean home, and only `--skill` installed, plus each
`--sibling` you name. Everything after `--` goes to the host CLI. `--jobs N` runs
N at once. `--fixture` gives every run a prepared project. Authentication,
`--pass-env`, `--credential-file`, the neutral paths and the environment list are
the adapter's (see [scoring.md](scoring.md#reference-adapter)); GitHub tokens are
never passed to a host unless named.

The report is JSON at `--output` and Markdown beside it. Nothing is written into
the skill, and the description is never changed.

**Stopping early.** Only the first use matters, so the probe ends a run as soon
as the host allows:

| Host | How the probe stops a run | Source |
|---|---|---|
| Claude Code | `--max-turns 1` by default; `--turn-limit N` changes it, `0` removes it; a `--max-turns` after `--` wins | Documented in the CLI reference, absent from `claude --help` 2.1.346. Observed with 2.1.347: a run that called the skill ended with `error_max_turns` and exit 1 after the call. |
| Codex | Nothing: `codex exec` 0.177.1 has no turn or spend limit | `codex exec --help`. Give `--sandbox read-only` after `--`, and `--timeout`. |
| Copilot CLI | Nothing for `-p`: `--max-ai-credits` is a spend cap of at least 30 credits and `--max-autopilot-continues` applies to autopilot | `copilot --help`, `copilot help limits` (1.0.125). Use `--timeout`. |

With one turn on Claude Code, a skill the agent would load only after another
first action (a file listing, say) reads as not triggered. That is the same
strict rule skill-creator's trigger check uses; raise `--turn-limit` to relax it
at the cost of longer runs.

**Measuring the description on Codex.** Codex 0.177.1 lists skills by name and
path only by default, so the description cannot affect its triggering. Pass
`--disable omit_skill_descriptions` after `--` to measure the description; the
report carries a note when you did not.

## Read the result

Each run is `triggered`, `not_triggered` or `undecided`:

- `triggered`: the captured session shows the skill used, by the host's rule
  below, anywhere in what the run recorded. `evidence` is the record that showed
  it.
- `not_triggered`: the model responded, the run ended normally (or at the
  probe's own turn limit), and no use was recorded.
- `undecided`: the adapter marked the run unusable (timeout, launch failure), no
  session was captured or readable, the session shows no model response, or the
  host exited with an error before finishing. **An undecided run is never
  counted as not triggered**, and every rate leaves it out.

Per query: `trigger_rate` is triggered runs over decided runs. Per group (`all`,
each split, `unsplit` when some queries have no split): `recall` is triggered
over decided runs on should-trigger queries; `false_trigger_rate` is triggered
over decided runs on should-not-trigger queries. Counts sit beside every rate;
read them before the rate.

- **Few runs, wide uncertainty.** Ten should-trigger queries at three runs each
  is thirty runs: a change from 24 to 27 triggered is well inside chance. Treat
  a difference as real only when it repeats, and compare against a second run of
  the unchanged description, the noise floor in
  [improvement.md](improvement.md).
- **`listed`.** Where the session records what the host showed the model, each
  run says whether the skill was in that listing, and `listing.others` names the
  other skills there. A run where the skill was not listed is an install problem,
  not a description problem.
- **Cost.** `cost` gives the runs, the tokens the sessions record, runs that
  recorded none, the adapter's wall time summed over runs, the probe's elapsed
  time, and, on Claude Code, the host's own dollar estimate.
- **Across hosts.** The three detection rules differ in strength, so a trigger
  rate on one host is not comparable with another's. Compare a skill with
  itself on one host, before and after a change.

## Why a clean home with one skill

Every run starts from an empty home with only the skill under test installed,
so your own skills, instructions, memory and earlier sessions cannot steer it.
That makes the number reproducible across machines and attributable to the
description, and it makes it a **best case**: in daily use the skill competes
with every other listed skill, and a host with a full listing budget shortens or
drops descriptions. A study of co-installed near-duplicates reports the intended
skill losing about one run in five to a similar neighbour (unverified, arXiv
2610.11647). To measure that competition, name the competitors with `--sibling`;
the result is then specific to that set.

A clean home is not an empty listing: each host still lists its own bundled
skills. Seen in December 2026: Claude Code 2.1.347 listed fifteen other skills
beside the one installed, built into the CLI or supplied by the machine's managed
configuration; Codex 0.177.1 lists `imagegen`, `openai-docs`,
`skill-creator` and `skill-installer`; Copilot CLI 1.0.125 lists
`customize-cloud-agent`. The probe reports what it saw under `listing.others`.

After you remove or trim any skill, re-run the probes of the skills that remain:
they shared the listing with it.

## What each host can show

| Host | A run used the skill when | Listing read from | Evidence level |
|---|---|---|---|
| Claude Code | A `Skill` tool call whose `skill` input names it (a `plugin:` prefix ignored), or a `/name` command in a user message | The transcript's `skill_listing` attachment | Hosted model: Claude Code 2.1.347 |
| Copilot CLI | A `skill.invoked` record naming it, or a `skill` tool request naming it | `<available_skills>` in the `system.message` record | Schema-derived (`skill.invoked` is in the session-events schema the CLI ships); observed with a stand-in model only: Copilot CLI 1.0.125 wrote the `skill` tool request and then `skill.invoked` to its event log |
| Codex | A command in the `codex exec --json` stream whose text names `<name>/SKILL.md` | The `<skills_instructions>` block of the saved rollout's developer message | Inferred: Codex has no skill event, and its own implicit-use detection reads the same signal. Observed with a stand-in model only: codex-cli 0.177.1 ran the `cat` of the installed `SKILL.md` and recorded it as a `command_execution` item |

All three were run through this probe in December 2026. Claude Code: four
queries, one run each, with a hosted model; both should-trigger queries called
the `Skill` tool as the first action and both near misses answered without it.
Codex and Copilot CLI: the real CLIs against a local stand-in model that
"loads" the skill whenever the prompt holds a keyword. **A stand-in shows the
plumbing works, never what a description does**: it decides by keyword, not by
reading the listing. No hosted-model probe has been run on Codex or Copilot CLI.
Session formats change between host versions; check a host's current `--help`
and records when detection stops matching.

## Screen skills by cost

```sh
python3 scripts/trigger.py screen --skills ~/.claude/skills --skills ~/.agents/skills \
  --session claude ~/.claude/projects/<slug>/<session>.jsonl --output /private/path/screen.json
```

`--skills` takes a skill directory, or a folder searched for directories holding
`SKILL.md` (symbolic links to directories are not followed; a skill's own
folders are not searched). It reads files and runs nothing in them. Per skill:

- **Always-on cost, per host.** The characters of the listing entry each host
  would show, and an approximate token count: characters / 4, rounded up. That
  is an approximation, not any host's tokenizer. Entry shapes are as the hosts'
  records showed them: Claude Code `- name: description when_to_use`, cut at
  1,536 characters; Codex `- name: (file: r0/name/SKILL.md)` by default and
  `- name: description (file: ...)` with descriptions on; Copilot CLI a `<skill>`
  block with name, description and location. The hosts' own framing text is not
  counted.
- **Listed or not.** A skill marked explicit-only costs nothing always-on, but
  each host reads its own mark, and the totals count only what each host lists:

  | Host | Explicit-only mark | Evidence |
  |---|---|---|
  | Claude Code | `disable-model-invocation: true` in `SKILL.md` | Documented: "removes the skill from Claude's context" |
  | Codex | `policy.allow_implicit_invocation: false` in `agents/openai.yaml` | Observed with a stand-in model, codex-cli 0.177.1: a skill with only the `SKILL.md` mark was listed with its description; one with the policy was not |
  | Copilot CLI | `disable-model-invocation: true` in `SKILL.md` | Documented field; observed with a stand-in model, 1.0.125: left out of the system message |

  A skill with the `SKILL.md` mark and no Codex policy is flagged.
- **Body.** Lines, characters and approximate tokens of `SKILL.md` after its
  front matter: paid each time the skill loads, not every session.
- **Files.** Counts under `references/`, `scripts/`, `assets/`, and elsewhere.
- **Limits.** Flags for a description past a documented limit:

  | Host | Limit | Evidence |
  |---|---|---|
  | Claude Code | Description plus `when_to_use` cut at 1,536 characters per entry; the listing gets about 1% of the context window (8,000 characters when unknown), and over budget the least-used skills lose their descriptions first | Documented: code.claude.com skills and settings pages, read 12 December 2026 |
  | Codex | Catalogue budget 2% of the context window, capped at 10,000 tokens; name at most 64 characters; descriptions omitted by default | Vendor source, openai/codex 640a5d9 (`skills_config.rs`, `parser.rs`); the default listing observed with a stand-in model |
  | Copilot CLI | Description at most 1,024 characters, name at most 64; no listing budget documented | Documented: github/docs 9fb6558, `cli-command-reference.md` |

  Copilot CLI's 1,024 characters is the tightest portable description limit.
  The screen does not model a host dropping descriptions when its listing budget
  is full.

The Markdown table is sorted by Claude Code always-on cost, unlisted skills last,
with totals per host.

**Applications in saved sessions.** `--session FORMAT PATH`, repeatable, with
`FORMAT` one of `claude`, `copilot`, `exec`, `rollout`, counts in how many of
the given sessions each skill was applied, by the same rules as the probe (on
Claude Code also `/name` commands; on Codex inferred from commands that open a
`SKILL.md`). The screen never looks for sessions: pass each one. It lists the
screened skills never applied in them and the applied skills outside the set. A
session that cannot be read is listed with its error. The counts are only as
complete as the sessions given: a Claude Code subagent transcript is its own
session, and a skill unused in last week's sessions may be used next week.

The screen recommends nothing. An expensive skill that is never applied is the
strongest candidate for a with/without comparison; a skill that is applied is
not thereby shown to help.
