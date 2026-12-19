# Proposer: one bounded change from the train cases' traces

**Packet → proposing agent → collect → the owner reviews, registers and retests.**

[propose.py](../scripts/propose.py) turns scored runs into at most one proposed change to one skill. It reads raw
traces of the train cases only, gives the held-out cases to the proposer as scores only, and ends in a proposal the
owner decides on. It never applies a diff to the real skill, never registers a proposal and calls no model except
through `run`, which launches an agent through the [reference adapter](scoring.md#reference-adapter).

```sh
# Stable command line. Run from the target project; paths may be relative.
python3 /installed/agent-eval/scripts/propose.py [--profile P] [--store DIR] pack \
  --skill <skill directory> [--suite <suite.json>] [--split <split file> | --all-train] \
  [--report <score.json>]... [--runs <adapter artifacts>]... [--observations <judged.jsonl>]... \
  [--ledger <ledger.jsonl>] [--comparison <comparison.json>] [--catalogue <catalogue.json>] \
  [--project <directory>] [--id <packet id>] [--output <new directory>] [--skill-name <name>] \
  [--include-workspace] [--max-lines 40] [--ngram 8]
python3 /installed/agent-eval/scripts/propose.py run --packet <packet> --host claude-code|codex|github-copilot \
  [--bin <cli>] [--timeout <seconds>] [--workspace-root <dir>] [--home-root <dir>] [--pass-env NAME]... \
  [--credential-file <file>]... [--allow-revealing-path] -- <host arguments>
python3 /installed/agent-eval/scripts/propose.py collect --packet <packet> [--workspace <edited copy>] \
  [--max-lines N] [--ngram N]
```

`pack` prints the packet directory on its first line, then what it included and left out; it exits 2 on a refusal.
`collect` exits 0 when the proposal is ready for review and 1 when it refused it.

## When to propose

Only once the instrument can judge the result: cases with fixtures and checks, a [noise floor](scoring.md#noise-floor)
from a second run of the incumbent, and a [split](intake.md#split-train-and-held-out) that keeps some cases from the
proposer. A proposal measured without them is accepted or rejected largely by chance. Most rounds should end in
`keep`, and `collect` treats a well-formed `keep` as a complete result.

## Pack

`pack` writes a packet to `<store>/<project-id>/proposals/<id>/`, where the project is the Git top level holding the
skill (its main checkout for a worktree), else the skill directory. Directories are 0700 and files 0600. It refuses
an `--output` inside a Git working tree that has a remote, as `evaluate.py validate` refuses held-out cases there.

```text
<packet>/
  manifest.json      what was packed from where, what was left out and why, the real skill's path and digest
  base/              the skill as packed: the diff's base, never edited
  agent/             what the proposing agent receives, copied fresh for each run
    BRIEF.md         its instructions
    skill/           a copy of the target skill: the only thing it may edit
    cases/<case>/case.json             a train case: prompt, variants, criteria, human decisions, notes
    cases/<case>/runs/<n>/             a train run's raw evidence: session.jsonl (or session-<n>.*),
                                       subagents/, rollout.jsonl, stdout.txt, stderr.txt, observation.json,
                                       judged-observation.json; workspace/ with --include-workspace
    scores.json      every train run with its criteria; each held-out case as scores only
    ledger/          the ledger's entries for this skill and the proposals they registered
    noise-floor.json the incumbent's noise floor, when one exists
    out/             where the agent writes proposal.json
  runs/<hash>-<n>/   the adapter's capture of each proposing run
  proposal.json, change.diff, collect.json    written by collect when nothing is refused
  refused/<time>/    what collect refused, kept for reading
```

- **Split.** The suite's declared `split` fields, the split file `intake.py split` wrote to
  `<store>/splits/<suite>-<hash>.json`, or `--split <file>`; they must agree. A suite with no split is refused unless
  `--all-train` says every case is train; the packet then says so, the brief tells the agent that any result is
  exploratory, and the decision rule decides on `"all"`. `--all-train` on a suite that has a split is refused.
  Retired train cases are not packed; a case outside the split is treated like a held-out one.
- **Train cases** come with their raw evidence, not summaries: transcripts, captures and judged observations of
  their runs, found from each report row's `provenance`, from `--runs` (an adapter run directory or a directory of
  them) and from `--observations`. A run's `home/` is never copied. Paths in a copied capture are rewritten to
  point into the packet; the store's location is replaced, so the capture does not lead to the held-out runs
  beside it. Criteria travel under `criteria`, not `outcome_criteria`, so the adapter's rubric check passes.
- **Held-out cases** come as scores only: per report, each case's runs, usable runs, passes, failures, runs
  without an outcome, task success and its 95% Wilson interval. Never a prompt, a criterion or a file of their runs.
  This is enforced by path and by text. Any input path at, inside or around a run of a held-out or unsplit case is
  left out and listed in the manifest. Then every packet file is read, JSON strings decoded, and one that repeats
  `--ngram` consecutive words of a held-out case's prompt, variant, criterion description or notes is removed and
  listed. Word runs the proposer may read anyway, in a train case or in the skill itself, do not count.
- **Never packed:** the suite file, a file holding `outcome_criteria`, and this skill's own files unless this skill
  is the target.
- **The ledger.** Entries whose `skill` is the target's name (SKILL.md's `name`, else `--skill-name`), with report
  paths dropped, and each registered proposal whose file still has the registered digest. A malformed ledger is
  refused, as `evaluate.py` refuses it.
- **The noise floor** comes from `--comparison` (a `compare --json` output with a `noise_floor`), else from the
  latest verdict for the skill in the ledger that recorded one.

## The brief

`BRIEF.md` is the proposer's whole instruction, written for any host: it names files and actions, never one host's
tools. It applies [improvement](improvement.md) to a packet:

- Read the transcripts, failed and costly runs first.
- [Attribute each failure to its layer](improvement.md#attribute-the-failure-before-fixing-it) before anything
  else. A failure of the task or criteria, the application, the environment, a tool or the judge earns no edit.
- Keeping the skill as it is is a valid and expected answer.
- Propose at most one bounded change, to the description or the body, within the line bound. A deletion is as
  valid as an addition.
- State the failure behaviour, not the failing content: no case prompt, criterion or expected answer goes into
  the skill.
- Before blaming a missing instruction, look for a copied example: a failure that repeats a pattern the agent
  read nearby (an existing file, a suppression comment, a legacy workaround) is the example's. Correct or delete
  it, or ban the pattern with a check that clears every existing violation; outside `skill/` that means `keep`
  with the example named.
- Read the ledger first and do not repeat a change already tried and not adopted.
- Edit `skill/` in place, or, for an agent that cannot edit files, write `out/change.diff` against `skill/`. Write
  `out/proposal.json` in the [proposal format](scoring.md#proposal): every lesson with a cue, the lesson and
  evidence pointers into the packet, and a [decision rule](scoring.md#decision-rule) aimed at the held-out cases with
  the owner's gates.

## Run

`run` launches one proposing agent through `adapter.py` with the packet's `agent/` directory as the fixture: a fresh
copy in a neutral working directory, a clean home and the adapter's short environment list. The prompt is one
neutral sentence pointing at `BRIEF.md`. The capture, with wall time and tokens, goes to `<packet>/runs/`; a second
`run` adds another attempt. Host arguments after `--` are the operator's: permissions so that the agent can edit
files in its working directory, and a spend limit where the host has one (Claude Code's `--max-budget-usd`, Copilot
CLI's `--max-ai-credits`; none was found for Codex).

A clean home is not a sandbox. The agent can still open files by absolute path, including the store. The brief
tells it to stay inside its directory and the packet points nowhere else, but only a host sandbox argument
enforces it. Say what was in reach when you report the run.

A packet can also be worked by hand: give an agent, in any host, a copy of `agent/` and collect with `--workspace`.

## Collect

`collect` reads the latest run's workspace, or `--workspace`, and writes `collect.json` with each check's result. It
refuses, and writes nothing where the owner would register it, when:

- `out/proposal.json` is missing or fails `evaluate.py proposal`;
- a file outside `skill/` and `out/` was added, removed or changed;
- the skill copy was edited and `out/change.diff` written as well, or a changed file is a link or not UTF-8 text;
- the diff names a path outside the skill (absolute, `..`, or through a link), or does not apply exactly, with no
  fuzz, to the skill as packed and to the real skill as it is now;
- the diff adds and removes more than `--max-lines` lines in total (40 by default, the packet's bound);
- the diff's added lines or the proposal repeat `--ngram` consecutive words (8 by default) of a held-out case's
  text, or of a train case's prompt, variant, criterion description or notes. A refusal names the case and the kind
  of text, never the text;
- a `keep` carries a diff, or a `change` carries none;
- a `change` has no `decision_rule`, or its rule names another skill, puts a skill or a rule on trial, waives the noise
  baseline, reorders the gates, changes `min_paired_cases` or `headroom`, or decides on cases other than the
  packet's held-out ones.

When nothing is refused it copies `proposal.json` byte for byte (registration hashes those bytes), writes
`change.diff` for a change, and prints the owner's next steps: review, apply on a branch with
`git -C <skill> apply <packet>/change.diff`, `evaluate.py proposal` and `register`, then the incumbent twice and the
candidate arm, decided by `compare --noise-baseline … --proposal`. Evidence pointers that name no packet file are
warnings, not refusals.

## Evidence and limits

- **Tested with stand-ins:** the packing rules, every refusal, the diff round trip and a stand-in agent on each of
  the three hosts through the adapter.
- **Observed with a hosted model, once:** Claude Code 2.1.347 in December 2026, through `run` with a clean home and
  the adapter's environment list, on a synthetic packet of two train cases and one held-out case. The agent read the
  brief, attributed the failure to a missing instruction, edited the skill copy and wrote a proposal that `collect`
  accepted: one added paragraph, a valid decision rule, nothing outside its directory. It cost 0.09 US dollars and
  134,213 tokens over 7 turns. That shows collection works on a real agent's output. It does not show that
  proposals are good.
- **Not observed:** a hosted run on Codex or Copilot CLI; a packet built from real sessions.
- **Inferences, not published thresholds:** the 40-line bound, the 8-word window and the 5-word floor below which a
  short text is not compared. An n-gram check catches copying, not paraphrase: the held-out split, scored by the
  retest, is what catches a change fitted to the cases.
