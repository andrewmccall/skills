# Current capabilities and limits of the `agent-eval` skill (local repository audit)

Sources and method. Every source is a local file in `/home/user/skills` at HEAD `beca76f` (2026-12-12; the audit began at `c272584` and the spots that commit changed, the upstream lock, `auto-drew-setup` and Auto Drew's eval guide, were re-read); no web source was used, so the web-search parts of the researcher guide do not apply. Citations are `path:line` relative to the repository root, with these prefixes: **AE** = `skills/engineering/agent-eval`, **AD** = `skills/engineering/auto-drew`, **EV** = `evals/engineering`. `plugins/` (generated copy) and `.claude/worktrees/` were ignored. Read-only commands run: `evaluate.py --help`, `evaluate.py profiles`, `evaluate.py validate` on the three suites, `git log`/`git show --stat`, and a JSON count of the suites. No agent, adapter or model call was made. Where a claim is "nothing does X", the evidence is the complete list of subcommands and scripts plus a text search, and it is listed under Gaps, not Cited Findings.

## 1. Walk the loop stage by stage: what exists, who performs it, what is absent

### Takeaway
The repository holds a careful, mostly manual **measurement instrument**: offline session extraction for three hosts, a judged-observation scorer with exclusion rules and a Wilson interval, blind packing with judge probes, a shape-checked keep/change proposal and a headless reference adapter. Everything that would join these into a loop (choosing what to review, turning sessions into replayable cases, generating and applying candidates, recording experiments, and starting any of it without a person) is prose guidance, a human or reviewing-agent task, or absent; several of those absences are stated design choices. Against the owner's ordered objective (correctness, then speed, then tokens, and removal of external skills that do not earn their place), it measures correctness through judged criteria, records wall time only for adapter-launched runs and tokens only when a judge types them in, has no with/without-skill arm, and ranks nothing.

### Cited Findings

#### Stage 1. Observing real work (sessions and task state on each host)
- `session.py` reads four formats: `rollout` and `exec` (Codex), `claude` (Claude Code), `copilot` (Copilot CLI) — `AE/scripts/session.py:14`; described in `AE/references/session-review.md:187-236`. It makes no model call and changes no source or Git state — `AE/scripts/session.py:2`, `AE/references/session-review.md:173-174`. Performer: script, started by a person or reviewing agent with explicit paths.
- Output is `evidence.json` (public events with source path, SHA-256 and line references, `suite_sha256`, `models`, gaps, rubric-exposure hits) and an unjudged `observation.json` with every coverage flag false and every outcome `null` — `AE/scripts/session.py:440-466`, `:505-509`.
- Excluded on purpose: reasoning/thinking, system, developer and injected messages — `AE/references/session-review.md:238`; `AE/scripts/session.py:444`.
- Sessions are the host's own saved logs. Nothing copies them into the store: "History retains TODO copies, not transcript copies or dirty code" — `AD/references/tracing.md:47`; "retain saved sessions if their host retention is temporary" — `AD/references/tracing.md:46`.
- Task state is captured by Auto Drew's `task.py`, not by `agent-eval`: it appends a row to `history.jsonl`, keeps a content-addressed copy of the TODO and links a session id, path, format and line bound under `~/.agent/auto-drew/<project-id>/<task-id>/` — `AD/scripts/task.py:38`, `:69-120`. `session.py --history` reads that file — `AE/scripts/session.py:333-381`.
- The checkpoint is run by the working agent because an instruction tells it to ("At those boundaries run this skill's `scripts/task.py`") — `AD/SKILL.md:232-235`. It is not enforced: "This is a small file helper, not an automatic host hook." — `AD/references/tracing.md:37`; "History is cooperative, not a host-enforced hook." — `AE/references/session-review.md:33`.
- The agent must already know its own session file: "Use only a session path the host gave you; never scan other sessions to guess one." — `AD/references/tracing.md:13-14`.
- Without retained history the reviewer passes sessions with `--session` and the current TODO with `--todo` — `AE/references/session-review.md:24-26`.
- Rubric-exposure leads are computed mechanically (suite file name/path, case id, criterion ids found in non-user events) and left for a judge — `AE/scripts/session.py:384-403`, `:452-457`.
- Token cost is not extracted into the observation: `cost` starts empty — `AE/scripts/session.py:464`; Copilot usage records are in the skipped set — `AE/scripts/session.py:127-131`; rollout `token_usage_record` is skipped — `AE/scripts/session.py:276`. `cost` is an optional judge-filled field — `AE/references/session-review.md:295`.
- Packets are "not automatically redacted" — `AE/references/session-review.md:243-244`.
- Post-merge observation: `rework.py` blames lines that later `fix:`/`perf:` commits rewrote within N days (default 14) — `AE/scripts/rework.py:20`, `:55-99`, `:108`. Each hit must be judged — `AE/references/session-review.md:452-454`. Performer: script, run by hand.
- Stated limits of capture: history "cannot recover intermediate edits never checkpointed, versions predating installation or abrupt interruption after the last update" — `AE/references/session-review.md:33-35`; "No historical code or environment snapshot is created." — `AE/scripts/session.py:448`.

#### Stage 2. Turning sessions or failures into reusable eval cases; growing and retiring a case bank
- A reviewer hand-writes "a small task-specific suite" per reviewed task and keeps it in the store — `AE/SKILL.md:51-54`; `AE/references/session-review.md:54-57`.
- For a change, the method asks for "a realistic regression case and a neighbouring negative or boundary case" — `AE/references/improvement.md:204-205`; delivery asks for "matching regression/boundary cases when it is a change" — `AE/SKILL.md:165-166`; repository rule: "Changes to routing need new boundary cases and recorded agent observations before claiming measured improvement." — `AGENTS.md:70-71`.
- The repository's bank is three hand-authored suites outside any installed skill: `scenarios.json` (47 scenarios, 71 prompts with variants; 17 positive, 16 boundary, 9 negative, 5 composition), `continuation.json` (38 cases) and `agent-eval.json` (6 cases) — counts from `evaluate.py validate` and a JSON count; "Hand-authored engineering scenarios" — `EV/suites/scenarios.json:3`.
- Some continuation cases were derived by hand from reviewed sessions: "retains prospective regression and scope cases from the reviewed MCP session" — `EV/README.md:53-54`; four from "the joint-delivery review", with their source in a private store path — `EV/README.md:62-67`; four from "a corpus review of one project (2026-12)" — `EV/README.md:69-73`.
- Suite schema: a case needs `id`, `prompt`, `outcome_criteria`; optional `human_decisions`, `variants`, `category`, and with a catalogue `expected`, `ceremony_budget`, `composition`, `tensions` — `AE/references/scoring.md:35-60`; validation in `AE/scripts/evaluate.py:102-149`.
- Diagnostics that bear on retiring a case exist only as report text in `compare`: "Criteria that did not discriminate" and "No headroom" — `AE/scripts/evaluate.py:569-589`, `:609-614`.
- No case in any of the three suites carries a `context` (and so no `context.fixture`) — JSON count; the adapter then runs in an empty directory — `AE/scripts/adapter.py:147-150`. "It has no synthetic success observations or live fixtures." — `EV/README.md:59`; "no fixture exists yet" — `EV/README.md:109-110`.
- A test keeps suites out of installed skills — `EV/tests/test_installed_eval.py:33`; rule in `AGENTS.md:63-64`.

#### Stage 3. What is being improved (the unit under evaluation)
- The unit is one bounded task ("Evaluate one bounded **task**, which can span several sessions") — `AE/references/session-review.md:49`; the comparison unit is "harness and instruction versions" — `AE/SKILL.md:3`. A variant is whatever is installed in the fixture: "with the variant under test already installed in it" — `AE/references/scoring.md:141-143`.
- Per-skill numbers exist only as routing metrics: per-skill precision and required recall over judged invocations, for cases that declare `expected` routes and have a catalogue — `AE/references/scoring.md:277-283`; `AE/scripts/evaluate.py:285`, `:386-389`.
- Auto Drew's catalogue lists 42 routed capabilities and does not list the entry skills `auto-drew` or `agent-eval` — `AD/eval/catalogue.json` (key count).
- The method distinguishes description from body in prose: "look at its description or trigger before its body. The description is what an agent sees when deciding whether to load the capability; no change to a body helps one never loaded." — `AE/references/improvement.md:132-134`; placement table — `AE/references/improvement.md:144-149`. One prospective case tests this (`lesson-already-in-target`) and has no fixture — `EV/suites/agent-eval.json:72-83`.
- Whether a skill was applied is a judge's reading of the transcript: "A skill-file read is not an invocation." — `AE/SKILL.md:73`; "The extractor emits **no inferred invocations or success**" — `AE/references/session-review.md:283`.
- How an application would show differs by host: a `Skill` tool call on Claude Code — `AE/references/session-review.md:198-199`; `skill.invoked` on Copilot CLI, "Schema only, not observed" — `AE/references/session-review.md:230-231`; Codex has "No skill tool" — `AD/references/harness/codex.md:12`. Auto Drew reads routed skills by path with the file-read tool because "the skill tool refuses most of them" — `AD/SKILL.md:15-17`.
- The only structural check on a description is presence and a 1,024-character limit — `scripts/validate-engineering.py:75`.
- Baseline means the current harness: "run the same task a few times with the current harness and a few times with the candidate" — `AE/references/improvement.md:194-195`; "Preserve the baseline" — `AE/references/improvement.md:203`. An optional third arm is a placebo (baseline plus generic text) — `AE/references/improvement.md:225-230`.

#### Stage 4. Running cases (adapters, fixtures, isolation, repeats, cost; live versus stand-in)
- `evaluate.py run` loops sequentially over every expanded case times `--attempts`, calls the adapter without a shell, sends only `schema_version`, `case_id`, `prompt`, `context` and (when repeating) `attempt`, default timeout 300 s, refuses to overwrite, and marks its own failures `unusable` — `AE/scripts/evaluate.py:655-687`, `:707-715`.
- `--isolation` is mandatory free text: "The scorer cannot verify it; the report prints it so a reader can." — `AE/references/scoring.md:103-104`; `AE/scripts/evaluate.py:660-661`.
- `adapter.py` supports `claude-code`, `codex`, `github-copilot`, each as one headless prompt — `AE/scripts/adapter.py:31-38`. It copies a fixture fresh per case, refuses a workspace holding the eval skill or a rubric, runs under a neutral path, refuses nine revealing words, records host version, a fixture digest and wall minutes, and moves the workspace into the artifacts — `AE/scripts/adapter.py:39-41`, `:44-74`, `:147-175`, `:201-212`.
- "It captures; it does not judge." — `AE/scripts/adapter.py:5`. Permissions, sandbox and model are the operator's arguments after `--` — `AE/scripts/adapter.py:13-14`.
- Isolation is checked for the workspace only: "a user-level install of this skill is still visible to the agent" — `AE/references/scoring.md:144-147`. A pilot run asks the agent what it can see; it "can show a leak but cannot prove there is none" — `AE/references/scoring.md:106-124`.
- Fixtures are prepared by the operator ("for example by the skills CLI") — `AE/references/scoring.md:141-143`. To test the evaluator itself the skill must be installed at user level, because the adapter refuses a workspace that holds it — `EV/README.md:114-117`.
- The question tool is absent in headless runs on all three hosts — `AD/references/harness/claude-code.md:11`, `codex.md:11`, `copilot.md:11`.
- Cost: "Agent/model costs and execution permissions are those of the external adapter." — `AE/references/scoring.md:100-101`. The adapter records `wall_minutes` only — `AE/scripts/adapter.py:205`.
- Live evidence (December 2026), from the repository's own table — `EV/README.md:131-137`, `AE/references/scoring.md:176-188`:
  - Claude Code: "One live run through the adapter; `session.py` read its transcript without gaps. It predates the neutral workspace".
  - Codex: "None: flags from `codex exec --help`".
  - Copilot CLI: real CLI 1.0.125 "in its documented offline mode, with a stand-in endpoint answering in place of a model"; "No run with a hosted model".
  - Neutral workspace, revealing-path refusal, version and digest, attempt directories and `unusable` marks: "no live agent run has exercised them on any host." — `AE/references/scoring.md:183-188`.

#### Stage 5. Judging
- The judge is "You or a separately instructed reviewing agent" — `AE/references/session-review.md:277-278`. "Use deterministic tests where they can decide outcomes." — `AE/references/session-review.md:280-281`; "An external judge (or deterministic task tests)" — `AE/references/scoring.md:231`.
- "Nothing here judges automatically: every captured run still needs extraction and a judge." — `AE/references/improvement.md:235-236`.
- Blind packing: `blind.py pack` copies each run under a shuffled id, writes a judge brief and keeps `key.json` outside the packet; `unpack` restores labels — `AE/scripts/blind.py:25-46`, `:73-122`, `:152-173`. Only the label is hidden; `pack` prints `Not blind:` where a label still appears — `AE/scripts/blind.py:115`, `:216-217`; `AE/references/session-review.md:345-350`. A packet holds runs of one case — `AE/scripts/blind.py:98-99`.
- Judge probes: planted `--control-pass`/`--control-fail` runs and `--duplicate` copies; `unpack` writes `probes.json` and exits 1 when a control was judged wrongly; the flip rate "is reported, not gated" — `AE/scripts/blind.py:125-149`, `:221-226`; `AE/references/session-review.md:385-396`.
- Calibration is a prose requirement: "score a calibration set of about ten tasks the owner has labelled, including known-bad ones, and report agreement by criterion kind. Until then, label results uncalibrated." — `AE/references/session-review.md:463-466`. Probes "do not calibrate a rubric" — `AE/references/session-review.md:469-473`.
- A second judge "from another model or one blind to the agent's final report" is suggested for a contested criterion — `AE/references/session-review.md:466-467`.
- A claim audit of the agent's final report is asked for in `review.md` — `AE/references/session-review.md:300-305`.
- "The scorer does not verify pointers or test claims." — `AE/references/session-review.md:305`; evidence fields are "pointers/attestations, not automatically verified artifacts" — `AE/references/scoring.md:236-237`.
- The rubric is frozen from the first TODO's Done block before outcomes are read, each criterion classified `intent`, `destination` or `proxy`, with a try-to-break-it checklist — `AE/references/session-review.md:96-120`.

#### Stage 6. Scoring and statistics
- Task success needs evidence for every criterion; any false fails; otherwise `null` — `AE/scripts/evaluate.py:317-326`. Exposed and unusable runs enter no rate — `AE/scripts/evaluate.py:236-243`.
- Metrics: task success, criterion pass rate overall and by kind, rubric exposure counts, missed human decision rate, avoidable questions, cost means, steps to first useful action, observed invocations, and routing metrics (precision, recall, zero-ceremony pass rate, ceremony ratio) — `AE/references/scoring.md:264-283`.
- A 95 % Wilson interval on task success — `AE/scripts/evaluate.py:226-233`, `:397`. "It treats runs as independent, so repeats of one case make it narrower than the evidence supports. No significance test is reported." — `AE/references/scoring.md:267`.
- `compare` refuses different suite fingerprints and different case sets, prints simple deltas, comparability warnings (profile, isolation, models), a no-headroom note, cases that moved and criteria that did not discriminate; outcomes and routes are in separate tables — `AE/scripts/evaluate.py:503-626`.
- `--strict` is a pass/fail gate over one scored file — `AE/scripts/evaluate.py:765-771`.
- Aggregation over several reviews is manual: "collect matching case definitions and observations into one suite and JSONL file" — `AE/references/session-review.md:435-437`.

#### Stage 7. Deciding (proposal, keep versus change, retest pre-registration)
- Every review ends in `proposal.json`: `decision` `keep` or `change`, a `reason`, and for `change` one or more lessons each with `cue`, `lesson` and `evidence` — `AE/references/scoring.md:336-367`; `AE/scripts/evaluate.py:629-641`.
- Optional `retest` with `threshold`, `if_better`, `if_same`, `if_worse` as non-empty text; refused on `keep`; refused when the three actions are the same text — `AE/scripts/evaluate.py:642-651`; `AE/references/scoring.md:369-373`.
- "The check establishes the shape, not the merit" — `AE/references/scoring.md:366-367`.
- Pre-registration is an instruction: "add `retest` to the proposal **before** any candidate run" and "A threshold written afterwards fits whatever happened." — `AE/references/improvement.md:179-186`.
- Keep is the default: "**No change is a result.** Most reviews should end with the harness as it is." — `AE/references/improvement.md:18`; conditions under which work is earned — `AE/references/improvement.md:21-34`.
- The decision is read off the Outcomes table of `compare`; routes are diagnostics — `AE/references/improvement.md:217-223`.
- Performer: the reviewing agent writes the proposal; the script checks its shape; the harness owner authorises any change — `AE/references/improvement.md:167-168`.

#### Stage 8. Generating candidate changes
- Candidates come from the reviewer applying seven friction lenses, a six-layer attribution table and four lesson tests (durable, changes behaviour, not already said, needs prose) — `AE/references/improvement.md:51-65`, `:78-102`, `:119-130`.
- One candidate at a time: "Make the smallest change" — `AE/references/improvement.md:209`; `compare` takes one `--baseline` and one `--candidate` — `AE/scripts/evaluate.py:716-719`. `blind.py pack` accepts two or more runs of one case — `AE/scripts/blind.py:75`.
- A cheap pre-check is described: run baseline and candidate a few times and read sessions side by side; it "needs no rubric and proves nothing about quality" — `AE/references/improvement.md:191-199`.
- Held-out cases are prose: "Hold out a few cases that the author of the change, human or agent, never reads." — `AE/references/improvement.md:206-208`; "on the held-out cases as well" — `AE/references/improvement.md:222-223`.
- Drafting help is optional and upstream: `../writing-for-agents/SKILL.md`, `../correct/SKILL.md`, "each read by path and only if installed" — `AE/SKILL.md:149-153`.

#### Stage 9. Applying, promoting, recording and rolling back a change
- A review does not apply changes: "Evaluation authorises these conditional reviews, not automatic harness edits, global configuration changes or external backlog messages." — `AE/SKILL.md:155-157`; "**A review does not authorise edits.**" — `AE/references/improvement.md:167-168`.
- Edits go to the authored source, never an installed or generated copy; third-party skills are left alone — `AE/references/improvement.md:160-166`.
- Promotion path for this repository's own skills: merged to `main`, installed "unpinned and track `main`" — `AGENTS.md:55-57`; "There are no release tags." — `README.md:48`; an installation updates by rerunning the two install commands — `docs/engineering.md:107-109`. The generated plugin package must be regenerated and CI checks equality — `AGENTS.md:48-51`; `.github/workflows/engineering.yml:39-40`.
- Rollback is the instruction "otherwise revert it" — `AE/SKILL.md:145-146`.
- Recording is per run: `review.md`, `report.md`, `score.json`, `proposal.json` under `<store>/<project-id>/<task-id>/<run-id>/`, outside the repository and the installation — `AE/SKILL.md:59-63`; default store under the home directory — `AE/scripts/evaluate.py:18`; Auto Drew's store `~/.agent/auto-drew` — `AD/eval/profile.json:5`.
- `review.md` keeps Accepted, Rejected and Backlog candidates "so that a later reviewer who meets it again has evidence of recurrence" — `AE/references/improvement.md:136-140`.
- The retest guidance asks to "Record harness revision and actual model and installed skill versions or snapshots when available." — `AE/references/improvement.md:213-214`. The scorer's row carries `label`, `provenance`, `isolation`, `models` — `AE/scripts/evaluate.py:369-382`; the adapter's `capture` block carries `host_version` and `fixture_sha256` — `AE/scripts/adapter.py:207-211`.

#### Stage 10. Running continuously
- The skill rejects automatic invocation: "This is a review capability, not a second working mode or an automatic end-of-task ritual." — `AE/SKILL.md:9-10`; "skip ordinary implementation and routine completion checks" — `AE/SKILL.md:3`; "The evaluator is a specialist capability, not a runtime hook or an orchestrator." — `AD/references/tracing.md:65-66`; "Use `agent-eval` for a requested session evaluation or harness comparison." — `AD/SKILL.md:252`.
- CI (`engineering.yml`) runs on push to `main`, pull requests and manual dispatch: package equality, validation, unit tests, suite validation and the synthetic contract with `--strict` — `.github/workflows/engineering.yml:2-49`. "CI checks package equality and the scorer's contract; it does not fetch upstream sources or measure real-agent performance." — `docs/engineering.md:252-254`.
- The only scheduler in the repository is the weekly upstream watch (Mondays 06:23 UTC), which moves the third-party lock in one rolling PR and dispatches the engineering checks; it runs no agent and no eval — `.github/workflows/upstream-watch.yml:5-6`, `:47-73`; `docs/engineering.md:111-123`.
- Setup installs skills and a worker agent definition per host; it writes no hook or schedule — `skills/engineering/auto-drew-setup/scripts/setup.py:368-397`; `skills/engineering/auto-drew-setup/SKILL.md:22-32`.
- Waking later depends on the host: "Watching beyond a turn uses the host's supported scheduling tools; the skill alone cannot wake later." — `docs/engineering.md:196-197`.

#### Stage 11. Cross-host parity

| Aspect | Claude Code | Codex | Copilot CLI | Source |
|---|---|---|---|---|
| Saved session | `~/.claude/projects/<slug>/<session-id>.jsonl`, subagents in `<session-id>/subagents/` | `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl`, or `codex exec --json` stdout | `~/.copilot/session-state/<id>/events.jsonl` | `AD/references/harness/claude-code.md:31`, `codex.md:30`, `copilot.md:30` |
| Reader evidence | Shape "inspected in November and December 2026 (Claude Code 2.1)" | `rollout`: "local Codex saved-session shape inspected"; `exec`: documented JSONL | Offline mode against a stand-in endpoint plus shipped schema; "no run with a hosted model" | `AE/references/session-review.md:189-236` |
| Skill application in the log | `Skill` tool call | No skill tool | `skill.invoked`, schema only | `AE/references/session-review.md:198-199`, `:230-231`; `AD/references/harness/codex.md:12` |
| Child runs | Subagent transcripts discovered and listed as gaps until added | No discovery in the reader | Sidechain records in the same log, schema only | `AE/scripts/session.py:325-329`, `:429-432`, `:147-149` |
| Model names | Assistant records | Rollout turn context; `exec` names none | Session start, message and model-change records | `AE/references/session-review.md:178-180` |
| Adapter capture | Transcript copied by `--session-id` | Stdout only (`exec`); no session id passed | Event log by `--session-id`, else stdout | `AE/scripts/adapter.py:31-38`, `:176-200` |
| Live adapter run | One, before the neutral workspace | None | Real CLI, stand-in model endpoint | `EV/README.md:131-137` |
| Explicit-only mark | `disable-model-invocation` in `SKILL.md` | `agents/openai.yaml` policy | `disable-model-invocation` in `SKILL.md` | `scripts/host-metadata.py:4-8` |
| Worker agent | Preloads `auto-drew` via `skills:` | Instructions read it; project-level `.codex/agents/*.toml` "was not loaded by `codex exec` in probes" | Preloads via `skills:` | `skills/engineering/auto-drew-setup/SKILL.md:29-30`; `AD/references/harness/codex.md:18`, `:28` |
| Headless question tool | Absent in `claude -p` | Absent in `codex exec` | Absent with `--no-ask-user` | `AD/references/harness/*.md:11` |

- The repository rule is parity: "include the required setup for all three hosts and document how each uses the shared skill" and "separate documented compatibility from execution evidence" — `AGENTS.md:10-18`.
- Profiles cannot carry host differences: "Host differences (Claude Code, Codex, Copilot CLI) are handled by the session formats and the reference adapter, not by profiles." — `AE/references/profiles.md:99-100`.

#### Cross-cutting: the owner's ordered objective (correctness, then speed, then tokens; remove external skills that do not earn their place)
The objective itself is the coordinator's statement of what the owner wants; it is not written in the repository. The findings below are what the evaluator records or supports today that bears on it.

Cost and time measures recorded:
- An observation's optional `cost` takes exactly three fields, `tokens`, `wall_minutes` and `parent_wakeups`, each a non-negative number — `AE/scripts/evaluate.py:23`, `:327-329`. The summary reports the mean of each over the runs that recorded it, with a count — `AE/scripts/evaluate.py:405-409`; `AE/references/scoring.md:273`. No median, spread or interval is computed for cost.
- Only `wall_minutes` is ever filled by a script: the reference adapter times the host CLI process — `AE/scripts/adapter.py:156-171`, `:205`. `session.py` leaves `cost` empty — `AE/scripts/session.py:464`. `tokens` and `parent_wakeups` are entered by the judge from what the sources show — `AE/references/session-review.md:295`.
- What the readers keep of token usage differs by host: the Codex `exec` reader keeps `usage` on turn events in the evidence — `AE/scripts/session.py:279-281`; the rollout reader skips `token_usage_record` — `AE/scripts/session.py:276`; the Copilot reader skips usage records — `AE/scripts/session.py:127-131`; the Claude reader keeps only text, tool-use and tool-result blocks — `AE/scripts/session.py:99-122`.
- Event timestamps are carried into the evidence where the source has them — `AE/scripts/session.py:243-244`, `:314-315`; no duration is derived from them.
- Unusable runs still contribute their cost: "cost and first-useful-step means still use what it recorded" — `AE/references/scoring.md:255`.
- Other effort measures: steps to first useful action, judged, and explicitly not time ("Latency steps are producer-observed harness steps, not elapsed time") — `AE/scripts/evaluate.py:461`; `AE/references/scoring.md:274`; avoidable questions per task — `AE/references/scoring.md:272`; ceremony ratio and budget, in catalogue weights that are "not tokens or money" — `AE/references/profiles.md:49`.
- In `compare`, the cost means sit in the Outcomes table beside task success, each with a plain delta — `AE/scripts/evaluate.py:498-500`, `:604-608`.

Comparing with and without a given skill:
- The scripts allow it only indirectly: a variant is whatever the fixture has installed (`AE/references/scoring.md:141-143`), so a fixture lacking one skill can be run and compared against one that has it. Nothing names, builds or documents such an arm.
- The adapter checks the workspace only; a user-level copy of the skill stays visible to the agent — `AE/references/scoring.md:144-147`.
- Auto Drew reaches external skills by a route line and a file path, and tells the agent what to do when the file is missing: "say so once, continue with ordinary judgement, and point to `auto-drew-setup`" — `AD/SKILL.md:65-67`.
- Per-skill numbers are routing precision and required recall over judged invocations, with `justified: false` for a permitted but unnecessary call — `AE/references/scoring.md:280-281`. They say whether a skill was applied when the rubric expected it, not what applying it did to the outcome or the cost.
- The guides already treat a skill as dispensable when outcomes hold: "a run that skips an expected skill and still meets every intent and destination criterion has not regressed" — `AD/eval/guide.md:38-39`.
- A removal needs evidence: "Prefer repairing or deleting an existing line to adding one; a removal needs evidence like any other change." — `AE/references/improvement.md:153-155`. The instructions lens looks for "always-loaded text that bore on nothing" — `AE/references/improvement.md:63`. Third-party skills are not edited: propose upstream or wrap — `AE/references/improvement.md:164-166`.
- Catalogue coverage of external skills is partial. The lock pins 50 skills from three sources (7, 42 and 1) — `skills/engineering/auto-drew-setup/upstreams.lock.json` (JSON count). The catalogue has 42 entries; 10 locked skills are not in it (`benchmark-checklist`, `blast-radius`, `code-review`, `correct`, `handoff`, `in-your-own-words`, `sharpen`, `statechart`, `typescript-best-practices`, `unslop`), five of which Auto Drew routes directly — `AD/SKILL.md:24-29`, `:52-55`. In a case that declares routes, an invocation of an uncatalogued skill is refused as "Unknown skill" — `AE/scripts/evaluate.py:197`, `:264`.
- The mechanics of removing an external skill exist: drop its route, run `update --pinned` (which "can only drop a skill no longer routed or needed, or add one the locked commit already ships"), accept, and `install --prune` — `docs/engineering.md:99-105`; `skills/engineering/auto-drew-setup/SKILL.md:66-68`. Selection is by route and declared need: "Selection starts from the `../<name>/SKILL.md` routes in `auto-drew` and `agent-eval`." — `docs/engineering.md:66-67`.
- The one removal on record (`retro` and `reflect`, commit `beca76f`) was made because "nothing routes to the upstream retro and reflect skills any more", not on a measurement.

Ranking candidates by an ordered objective:
- The decision rule is prose: decide on the Outcomes table of `compare` — `AE/references/improvement.md:217`; "Keep or reject a change on the first; use the second to explain it." — `AE/references/scoring.md:309-310`. One ordering is stated in words: "Lower ceremony is not improvement if task success falls." — `AE/references/session-review.md:413`.
- `compare` takes one baseline and one candidate and prints every metric with a delta — `AE/scripts/evaluate.py:592-626`, `:716-719`. The retest threshold is free text — `AE/scripts/evaluate.py:642-651`.
- Criterion `severity` is validated and printed in findings, and enters no metric — `AE/scripts/evaluate.py:96-99`, `:486-487`. Criterion `kind` yields separate pass rates — `AE/scripts/evaluate.py:404`.

### Inferences
- The loop as built is: person asks → script extracts → agent or person judges → script scores → agent writes a proposal → script checks its shape → owner authorises → person edits, reruns and compares. Scripts cover the arithmetic and the integrity checks; every step that needs a decision is manual.
- Because headless runs have no question tool and the adapter sends one prompt, a launched case can show escalation or guessing of a human decision but cannot play out an answered question. Multi-turn tasks are measurable only from saved real sessions.
- Routing metrics could serve as a trigger test for routed skills, but only after a judge has read each transcript and marked invocations, so there is no cheap trigger check; and because Auto Drew reads routed skills as files, "applied" versus "read" is a judgement on every host.
- The Wilson interval over repeats of the same cases, with no paired or per-case analysis, means the tool can warn that a difference is unconvincing but cannot say when one is convincing.
- Toward the owner's ordered objective the evaluator has the first term and fragments of the other two. Correctness is its best-developed measure (evidenced criteria by kind, exclusions, an interval). Speed is wall minutes of a launched run, or whatever a judge types in for a real session. Tokens are judge-typed on every host. Nothing combines the three.
- A with/without comparison by deleting a skill's file is confounded for Auto Drew: the route line stays, and the agent is told to announce the missing file and carry on, so the "without" arm differs by more than the skill. A clean ablation has to remove the route as well, which is an edit to the authored source.
- Routing precision can show that a skill is called without need, and a case can show that outcomes hold when it is skipped, so the scorer can supply evidence that a skill is not earning its place on the cases judged. It cannot show what the skill costs (its tokens, its time, the context its description occupies) or what it adds to correctness.
- Host asymmetry is largest for Codex: no live adapter run, no session id passed to the CLI, no child-run discovery, no skill tool record. Copilot is second: reader verified only against a stand-in endpoint.

### Gaps
Each item is an observation about the code or guides, tied to the stage it blocks. "Not found" means: not among the subcommands `validate, profiles, proposal, score, run, compare` (`AE/scripts/evaluate.py:697-719`), not in `session.py`, `blind.py`, `adapter.py`, `rework.py`, `task.py`, `trace.py`, and no match in a text search of the authored tree.

- **Stage 1 (manual, partial).** No session discovery or selection: a person names each session path. No hook or host event records a session at its end; the checkpoint depends on the agent following an instruction and knowing its session path. No policy in code for which tasks get reviewed (the guide says "Review representative ordinary work and notable friction" — `AE/references/session-review.md:433-435`). No index of tasks reviewed versus not. Transcripts are not retained by the store. Task-history capture lives in `auto-drew`, so a project without that bundle has no checkpoint writer. Token usage is not lifted from the logs. No redaction.
- **Stage 1 (unverified).** Copilot skill, subagent, error and abort records follow the schema only; the Codex rollout reader is called "a compatibility reader, not a promised stable host interface" (`AE/references/session-review.md:191-192`); no reader has a version check against the host CLI.
- **Stage 2 (missing).** No command turns an `evidence.json` or a judged observation into a suite case, and none captures a starting repository state as a fixture; the extractor states it creates no code snapshot. No fixture exists for any of the 91 cases. No fields or tooling for a case's origin, date, status or retirement; no dedupe; no record of which cases have saturated beyond the per-comparison "did not discriminate" text.
- **Stage 3 (missing).** No with-skill versus without-skill arm is named or built; "baseline" is the current harness. No trigger test for a skill description (a set of should-load and should-not-load prompts run against a host and checked mechanically) was found; the entry skills are not in the catalogue. Commit `e31b922` says a description was sharpened after "the trigger suite" and "probes", and commit `a0f4dce` says each harness fact "comes from a headless probe"; no such suite, probe script or result is in the repository.
- **Stage 4 (manual, unverified).** Building a fixture with a given variant installed is manual for each host; nothing builds baseline and candidate fixtures from two revisions of the skills repository. Runs are sequential with no budget cap, cost estimate or resume. Isolation is a statement, checked only inside the workspace. No live adapter run on Codex; none on any host with the current adapter features.
- **Stage 5 (manual, missing).** No script starts a judge or runs a task's own tests as an outcome check; deterministic graders are recommended but there is no place in the suite schema to declare a check command. No calibration set exists in the repository and no code computes judge-owner agreement, so by the skill's own rule every result is uncalibrated. Judge identity and model are recorded only in free-text `review.md`.
- **Stage 6 (partial).** No paired statistic, no interval on a difference, no handling of repeats as clustered, no trend over time or across reviews; `compare` is pairwise only.
- **Stage 7 (partial).** Pre-registration is not enforced: the proposal carries no timestamp or hash tying it to runs, `retest` is optional, the threshold is free text that nothing evaluates against `compare` output, and `compare` does not read the proposal. A lesson has no structured field for its layer, target file or the edit itself.
- **Stage 8 (missing).** Nothing proposes a change automatically; no support for several candidates beyond packing them for one judge; no search of any kind (hill climbing, Pareto or population methods: no code, no mention). Held-out enforcement is prose only: the suite schema has no split, `run` executes every case, and the frozen suites sit in a public repository.
- **Stage 9 (missing).** No experiment ledger: no file or command that lists which change was tried, against which cases, with what result and what was decided. Proposals, rejected candidates and backlog items sit in per-run directories in a per-machine private store; recurrence across reviews ("the same friction shows in more than one reviewed task") has no query to support it. No link between a commit to a skill and the proposal or retest that justified it. Own skills have no versions or tags, so rollback is a Git revert plus reinstall on each host and scope. Harness revision and installed-skill version are not fields the scorer carries.
- **Stage 10 (absent, partly by design).** No scheduler, hook, CI job or trigger starts a review, a retest or the T+N rework rescore. CI never runs an agent and holds no model credentials. Third-party skill updates arrive weekly as a diff to review, with no behavioural check.
- **Stage 11 (unverified).** See the parity table; the evidence levels differ per host at capture, run and skill-detection.
- **Objective, correctness first (partial).** Measured through judged criteria; uncalibrated by the skill's own rule, with no automated grader and no recorded real result. Severity does not weight anything.
- **Objective, speed second (partial).** `wall_minutes` is automatic only for adapter-launched runs and covers the whole CLI process. For real sessions nothing derives elapsed time, active time or time to first useful action from the timestamps the readers already keep. Cost is summarised as a mean with a plain delta: no spread, no interval, no per-case pairing.
- **Objective, tokens third (manual).** No reader totals tokens into the observation; three of the four formats drop or ignore usage records. No input/output/cache split, no money, no per-skill attribution of tokens, and no measure of the standing context cost of an installed skill's description or of always-loaded text (only two word limits in `scripts/validate-engineering.py:61-64`).
- **Objective, ordering (missing).** No code or guide states an order of precedence among correctness, time and tokens, a tolerance within which two variants count as equally correct, or a tie-break. `compare` ranks nothing and handles two variants only; the threshold that would encode the order is free text.
- **Objective, removing unearned external skills (missing).** No with/without arm, no fixture builder that installs the bundle minus one skill, no per-skill uplift or cost figure, and no procedure or threshold for deciding that an external skill has not earned its place. Ten of the 50 locked external skills are outside the catalogue, so their use cannot be scored in a routed case at all. The weekly upstream watch reviews diffs of external skills and lists new ones; it carries no behavioural evidence for keeping, adding or dropping one. The method's default of `keep` and its rule that a removal needs evidence mean an unearned skill stays until someone builds that evidence by hand.

## 2. What has the repository actually recorded about real agent behaviour?

### Takeaway
No real-agent observation or score is stored in the repository. It contains synthetic contract fixtures, prospective never-run cases, a few figures quoted in prose from reviews whose data lives in a private store, and a short table of adapter execution evidence that the repository itself says is not a measurement of behaviour.

### Cited Findings
- All 71 rows of `EV/suites/contract.jsonl` carry provenance `synthetic-fixture-not-agent-performance` and label `synthetic-contract` (JSON count); a test asserts the report says "not measured agent performance" — `EV/tests/test_evaluate.py:31-36`.
- "The 71-prompt contract is synthetic scorer validation, not measured agent performance." — `EV/README.md:45-46`.
- "Synthetic fixture success validates the scorer, not actual agent routing." — `AGENTS.md:69-70`.
- Every scorer report opens with: "Scores recorded evidence. Synthetic fixtures test the scorer; they are not measured agent performance." — `AE/scripts/evaluate.py:446`.
- Continuation suite: "It has no synthetic success observations or live fixtures." — `EV/README.md:59`; "these prospective cases do not establish improved candidate behaviour" — `EV/README.md:66-67`; corpus-review cases "have no recorded agent outcomes" — `EV/README.md:72-73`; diagram and PR cases likewise — `EV/README.md:78-79`, `:84-85`.
- Evaluator's own suite: "There are no recorded agent outcomes: validation checks rubric structure, and nothing here measures how an agent applies the method." — `EV/README.md:110-112`; a test asserts no result file sits beside it — `EV/tests/test_improvement.py:100-102`.
- Execution evidence table ends: "None of this is a measurement of Auto Drew or of any agent's behaviour." — `EV/README.md:139`.
- Figures quoted in prose from a real review: "A corpus review of one project (2026-12) judged seven merged tasks twice. A rubric of proxies (\"merged, green, good report\") passed 7/7; a rubric with intent and destination criteria passed 0/7, and later fixes rewrote 36–46 % of one wave's merges." — `AE/references/session-review.md:122-125`.
- From the same review: "Agents in that review rarely misreported (2 false of 124 claims) but reported true facts about the wrong things" — `AE/references/session-review.md:303-305`.
- Reviews of real sessions are referred to as the source of prospective cases ("the reviewed MCP session", "the joint-delivery review"), with the saved review in a path under `~/.agent/auto-drew/` — `EV/README.md:53-54`, `:62-67`.
- One observed host behaviour is recorded in a commit message: a parent agent "is woken each time a delegated agent ends its turn (observed in Claude Code)" — commit `711c364`.
- The `reports/` directory is empty (directory listing).

### Inferences
- The quoted figures (7/7 versus 0/7, 36–46 %, 2 of 124) show the method has been applied at least once to real work, but they are anecdotes in guidance text: the suites, observations, judge identity and scores behind them are not in the repository and cannot be re-scored from it.
- No before/after measurement of any instruction change exists in the repository; every change to `auto-drew` or `agent-eval` in the recent history was merged without a recorded paired retest.

### Gaps
- The private store (`~/.agent/auto-drew`, `~/.agent/agent-eval`) is on the owner's machine and was not available here; it may hold real reviews, scores and proposals. What it holds, and on which hosts, could not be established.
- The trigger suite and headless probes named in commits `e31b922` and `a0f4dce` are not in the repository; their size, hosts and results are unknown.

## 3. How much of the loop is manual judgement by design, and where do the guides reject automation or state a limit?

### Takeaway
The guides argue for human or agent judgement at extraction boundaries, judging, attribution and the decision, and they reject automatic invocation, automatic judging, automatic edits and per-invocation logging in so many words. These should be read as deliberate positions; the absences in stages 2, 8, 9 and most of 10 are not argued for anywhere and read as gaps.

### Cited Findings
Explicit rejections of automation:
- Not automatic at task end: "This is a review capability, not a second working mode or an automatic end-of-task ritual." — `AE/SKILL.md:9-10`.
- Not a hook or orchestrator: "The evaluator is a specialist capability, not a runtime hook or an orchestrator." — `AD/references/tracing.md:65-66`.
- No automatic edits: "it does not replace outcome checks or automatically edit the harness. No extra logging call is needed for every skill invocation." — `AE/references/session-review.md:8-9`; "Evaluation authorises these conditional reviews, not automatic harness edits, global configuration changes or external backlog messages." — `AE/SKILL.md:155-157`; "**A review does not authorise edits.**" — `AE/references/improvement.md:167`.
- No automatic judging: "Nothing here judges automatically: every captured run still needs extraction and a judge." — `AE/references/improvement.md:235-236`.
- No inferred invocations: "The extractor emits **no inferred invocations or success**, and coverage starts false." — `AE/references/session-review.md:283-284`.
- No session scanning: "never scan other sessions to guess one" — `AD/references/tracing.md:13-14`.
- No routine tracing: "Do not call it after every skill." — `AD/references/tracing.md:85`.
- Profiles cannot extend behaviour: "Profiles hold data and guidance. They cannot run commands, add extractors or change scoring" — `AE/references/profiles.md:97-98`.
- No editing of third-party skills: "Do not edit it in place." — `AE/references/improvement.md:164-166`.

Judgement kept by design:
- Change is the exception: "**No change is a result.** Most reviews should end with the harness as it is. A change the evidence does not argue for is a regression: it costs context on every later task and buys nothing." — `AE/references/improvement.md:18-20`.
- Attribution before fixing: "**Do not default to the instructions.** They are the layer a reviewer can edit, which is why they get blamed." — `AE/references/improvement.md:92-93`.
- Structure before prose: "**Enforce before you instruct.**" — `AE/references/improvement.md:73-76`; "Prefer a structural fix (test, type, schema, script, hook, repository layout) to more prose." — `AE/SKILL.md:138-139`.
- Routes are judgements: "Expected routes are judgments to revisit with evidence, not objective ground truth." — `AE/references/scoring.md:59-60`; outcomes decide, routes explain — `AE/references/improvement.md:217-220`.
- The agent must not see its rubric; an agent under test "must not have this skill, the suite or earlier reviews of the same task within reach" — `AE/SKILL.md:93-95`.
- Transcript content is data, not instruction — `AE/SKILL.md:44-45`; `AE/references/improvement.md:43-46`.
- An owner-labelled calibration set precedes trust in a rubric — `AE/references/session-review.md:463-466`.
- Sending a transcript to another vendor's model needs consent (stated for the routed `show-me-your-work` review) — `docs/engineering.md:75-78`.

Stated limits:
- Readers are compatibility readers, "not a stable host interface" — `AE/references/session-review.md:191-192`, `:204-206`, `:218-219`.
- Isolation: "The scorer cannot verify it" — `AE/references/scoring.md:103-104`; the pilot "cannot prove there is none" — `AE/references/scoring.md:122-124`.
- Blindness: "Only the label is hidden." — `AE/references/session-review.md:345`; a duplicate's flip rate "is a lower bound" — `AE/references/session-review.md:377-379`.
- Statistics: "No significance test is reported." — `AE/references/scoring.md:267`; "one task is a diagnosis, not a reliable performance estimate" — `AE/references/session-review.md:414`.
- Replay: "Rescoring baseline observations proves scoring reproducibility, not improved agent behaviour." — `AE/references/improvement.md:232-233`; no model-state rewind — `AE/references/scoring.md:296-298`.
- History: "cannot recover intermediate edits never checkpointed" — `AE/references/session-review.md:33-35`.
- Claims: "Never claim behaviour improved because synthetic fixtures or a rescoring passed." — `AE/SKILL.md:115-116`.
- Privacy: "Keep raw evidence private by default." — `AE/SKILL.md:114`.

### Inferences
- Deliberate and argued: on-request invocation only; a judge (person or separately instructed agent) for every observation; no automatic harness edits; owner authorisation; keep as default; one smallest change; outcomes over routes; rubric kept away from the agent; no session scanning.
- Not argued either way (so a gap, not a position): the absence of a case-from-session tool, fixture capture, an experiment ledger, a cross-review index, a description trigger test, a no-skill arm, a scheduled rework rescore, automated proposal of candidates, and paired statistics. The guides describe the manual equivalent of several of these (regression case, held-out cases, Rejected and Backlog lists, T+N rescore) without tooling.
- Two design positions constrain any automation added later: a continuous loop must not expose suites or earlier reviews to the agent under test, and it must stop at a proposal unless the owner has authorised edits.
- "Deterministic tests where they can decide outcomes" is an opening the guides already grant: automated graders are consistent with the method, only unbuilt.

### Gaps
- The guides do not say whether a scheduled or hook-started *review* (as opposed to an automatic *edit*) would be acceptable; "not an automatic end-of-task ritual" rules out per-task invocation but says nothing about periodic sampling.
- No guide states how many reviews or runs are affordable, so the intended scale of manual judging is unknown.

## 4. Which pieces are built but unused or unverified?

### Takeaway
Most of the measurement-trust machinery added on 2026-12-11 has run only against synthetic records and stand-in executables. The paired retest path, the judge probes, the calibration step and all three suites have no recorded real use in the repository.

### Cited Findings
- `agent-eval.json`: six prospective cases, "no fixture exists yet", "no recorded agent outcomes" — `EV/README.md:104-112`.
- `continuation.json`: "its validation checks only rubric structure" — `EV/README.md:59-60`. `scenarios.json`: only synthetic observations — `EV/README.md:45-46`.
- The frozen suites predate criterion kinds: `validate` reports "47 of 47 scenarios have no intent criterion" for `scenarios.json` and "34 of 38" for `continuation.json` (command output), while the guide says "proxies passing while intent or destination fail is the signature of work that merged but missed" — `AE/references/session-review.md:417-419`.
- Adapter on Codex: "Tested against a stand-in executable only: no live run." — `AE/references/scoring.md:179`.
- Adapter on Claude Code: the one live run "predates the neutral workspace, which is tested against a stand-in executable only" — `AE/references/scoring.md:178`; not run live: "The neutral workspace, attempts and probes with a live agent" — `EV/README.md:135`.
- Copilot reader: skill, subagent, error and abort handling is "Schema only, not observed" — `AE/references/session-review.md:230-236`; "no real Copilot file is in the repository" — commit `cf019fe`.
- Judge probes, neutral workspace, hardened capture: "Tested against stand-in executables and synthetic fixtures only; no live agent run exercised these changes." — commit `08195d3`.
- Tests make no model call: "None makes a model call." — `EV/README.md:129`.
- Calibration: required before trusting a rubric (`AE/references/session-review.md:463-466`); no calibration set or agreement computation was found in the repository.
- `rework.py` is tested "on a temporary Git repository" — `EV/README.md:73-74`.
- `trace.py` "remains available for an adapter without saved session output" as an optional path — `AD/references/tracing.md:84-86`.
- Naming carried over: the catalogue and frozen suites still use `retro` and `reflect`, now as names for the method's two steps — `AD/eval/guide.md:59-63`; `AD/eval/catalogue.json:23`, `:76`. The upstream skills of those names "are no longer routed or installed: the lock dropped them" — `AD/eval/guide.md:65-67` (commit `beca76f`). So two catalogue entries name no installed skill.
- Codex project-level custom agents: "documented but was not loaded by `codex exec` in probes" — `AD/references/harness/codex.md:28`.
- The profile's `suite` hook is unused by the one profile that exists (Auto Drew's names store, catalogue and guide only) — `AD/eval/profile.json:1-8`; by design, since an installed profile must carry no rubric — `AE/references/profiles.md:70-73`.

### Inferences
- The placebo arm, the probe-before-retest contrast, held-out cases and the pre-registered retest are documented procedures with a shape check for one of them; none has an example run, so their cost and practicality on three hosts are unknown.
- `compare`'s refusals and warnings are well tested as code, but no pair of real reports has been compared in the repository, so whether its output is enough to make a keep/revert decision in practice is untested.
- The suites cannot be run as they stand: without fixtures the adapter would start each agent in an empty directory, which fits none of the implementation prompts.

### Gaps
- Whether the owner has run any of this privately (in the store, on any host) cannot be told from the repository.
- No record of how long a review, a judged observation or a paired retest takes, in time or tokens.

## 5. What does the design assume about the user and about cost?

### Takeaway
The design assumes one owner working on one machine across three hosts with a personal, public, unversioned skills collection, who personally authorises changes, labels calibration tasks and supplies known-good runs. Cost is treated qualitatively: runs are called expensive, small samples are expected, context length is the cost most consistently guarded, and nothing in code budgets tokens or money.

### Cited Findings
Who the user is:
- "Andrew uses Claude Code, OpenAI Codex and GitHub Copilot. Skills and supporting workflows should be agent agnostic." — `AGENTS.md:5-6`.
- "A personal repository of small, composable agent skills." — `README.md:3`.
- A validation command with an absolute path in one user's home directory — `AGENTS.md:40`.
- The owner is the labeller and verifier: "tasks the owner has labelled" — `AE/references/session-review.md:463-465`; a control-pass is "a run the owner has verified" — `AE/references/session-review.md:367-369`; a harness change "needs its owner's authorisation" — `AE/references/improvement.md:167-168`.
- Local, single-machine state: stores under the home directory — `AE/scripts/evaluate.py:18`, `AD/scripts/task.py:38`; "Keep raw evidence private by default." — `AE/SKILL.md:114`; "One writer per task." — `AD/scripts/task.py:110`.
- Public repository: "The repository is public. When an adapter runs these suites against a live agent, block the repository's GitHub hosts for that agent" — `AD/eval/guide.md:53-55`.
- Distribution: own skills "installed unpinned and track `main`" — `AGENTS.md:55-57`; no release tags — `README.md:48`; third-party skills pinned by a reviewed lock — `AGENTS.md:51-55`.
- Each host has its own skill directory, so an install is per host and per scope — `docs/engineering.md:9-10`.
- Shared instructions stay canonical; host setup must cover all three hosts; unsupported capabilities are documented — `AGENTS.md:10-14`.
- The evaluator is meant to be generic beyond this user: "The skill names no bundle, host or project." — `AE/SKILL.md:13-14`; "keep bundle and project names out of it" — `AGENTS.md:58-59`; a test enforces it — `EV/tests/test_improvement.py:59`.

Cost:
- Catalogue costs "are rough relative weights for comparing ceremony, not tokens or money" — `AE/references/profiles.md:49`.
- Run cost fields are optional `tokens`, `wall_minutes`, `parent_wakeups` — `AE/scripts/evaluate.py:23`; reported as means over runs that recorded them — `AE/scripts/evaluate.py:405-409`.
- "Agent/model costs and execution permissions are those of the external adapter." — `AE/references/scoring.md:100-101`.
- "A paired retest is expensive." — `AE/references/improvement.md:193`; the placebo "costs a third run of every case" — `AE/references/improvement.md:229-230`.
- Small samples are expected: "5 passes of 5 spans 0.57 to 1" — `AE/references/scoring.md:267`; "One run settles little." — `AE/SKILL.md:108-110`; the calibration set is "about ten tasks" — `AE/references/session-review.md:464`.
- Context is the cost guarded in code and prose: a needless change "costs context on every later task" — `AE/references/improvement.md:19-20`; word limits enforced on `auto-drew/SKILL.md` (1,800) and `worker.md` (200) — `scripts/validate-engineering.py:61-64`.
- Dependencies are minimal: "The JSON formats need no dependencies." — `AE/references/scoring.md:14-15`.
- CI has read-only permissions and no model step — `.github/workflows/engineering.yml:28-49`.
- Judge bias is tied to model family: "one from the implementer's model family tends to pass" — `AE/references/session-review.md:462-463`.

### Inferences
- With one owner as sole labeller, authoriser and source of known-good runs, the owner's time is the binding cost of the current method; each review needs a hand-written suite, a judged observation and a proposal.
- Three hosts triple the work at stage 4 (three fixtures, three installs, three permission setups) and at promotion (reinstall per host and scope), and the hosts' models differ, so a result on one host does not transfer without a rerun.
- Unpinned own skills mean an installed copy cannot be tied to a revision after the fact, which weakens any later attempt to attribute a real session to a harness version.
- A public repository plus the rule that the agent must not reach its rubric means any automated runner needs network blocking or a private case store.
- Having three hosts from different vendors gives the owner a ready supply of judges from another model family, which the calibration guidance favours; nothing in the repository uses this.

### Gaps
- No stated budget (tokens, money, hours per week) for evaluation or improvement work, and no measured cost of a review or retest on any host.
- No statement of how many projects or tasks per week produce sessions, so the available volume of real observations is unknown.
- Whether other users of the published skills are expected to run the improvement loop, or only the owner, is not stated beyond the generic-evaluator rule.
