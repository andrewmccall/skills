# Ablation: does a rule earn its place?

**Ablate → register → without-rule twice → with-rule once → compare. Undecidable deletes nothing.**

A rule is one section, paragraph, list item or line of a skill's instructions: a route line in an index, a paragraph
of advice, a step in a checklist. Every rule costs context on each run that loads its file. A rule that measurably
helps stays; one that does not is deleted. [ablate.py](../scripts/ablate.py) writes the skill without the rule, and
the [decision rule](scoring.md#decision-rule) with `"roles": "rule"` decides, in the same ordered gates as any
change. The incumbent is the skill without the rule; the candidate is the skill with it. The rule has to win.

```sh
# Stable command line. Run from the target project; paths may be relative.
python3 /installed/agent-eval/scripts/ablate.py [--profile P] [--store DIR] --skill <skill directory> \
  [--file SKILL.md] (--heading TEXT | --item TEXT | --paragraph TEXT | --line TEXT | --lines A-B)... \
  [--held-out CASE]... [--id ID] [--output DIR] [--project DIR] [--dry-run]
```

It prints the ablation directory on its first line (none with `--dry-run`), then for each rule the lines it
removes, numbered, with their size, approximate tokens and digest, then the commands below. It exits 2 on a
refusal and writes nothing then. It never edits the real skill, registers a proposal or runs an agent.

## Choose rules

Pick the rules you doubt: ones no failure ever needed, ones repeated elsewhere, advice no check enforces. A rule
that recurs and matters is better promoted to a check (a test, a hook, a script) than kept as prose; a rule nobody
can show helps is better gone. [trigger.py screen](triggering.md#screen-skills-by-cost) shows which skills carry
the most text.

## Select a rule

Each selector must match exactly one place in `--file` (default `SKILL.md`); zero or several matches are refused,
with the line numbers found. TEXT is an exact substring of the file.

| Selector | Removes |
|---|---|
| `--heading TEXT` | A Markdown heading and its section, up to the next heading of the same or a higher level. TEXT is the heading line with its hashes (`## Verify`) or its text alone at any level. |
| `--item TEXT` | The innermost list item holding TEXT, with its wrapped lines and nested items. |
| `--paragraph TEXT` | The block of consecutive non-blank lines holding TEXT, stopping at headings and code fences. |
| `--line TEXT` | The one line holding TEXT. |
| `--lines A-B` | Lines A to B, 1-based and inclusive. |

Headings and list markers inside fenced code or the front matter are not structure. A removal that reaches the
front matter is refused: the description is metadata, tested with `trigger.py probe`. When the removed block sat
between two blank lines, one of them goes with it. Run with `--dry-run` first to read what each selector removes.

**Several rules make several arms, never one.** Each selector gets its own copy without that rule alone, its own
proposal and its own verdict. Removing two rules at once could not say which one mattered.

## What it writes

In `<store>/<project-id>/ablations/<id>/` (the profile's store, else `~/.agent/agent-eval`), directories 0700 and
files 0600 (executable files 0700). It refuses a directory inside a Git working tree with a remote, or inside the
skill.

```text
<ablation>/
  manifest.json            the skill, the file, every rule and the commands
  with/<skill>/            a snapshot of the skill as ablated: the candidate arm installs it
  rules/<n>/
    without/<skill>/       the snapshot without rule n: its incumbent arm installs it
    change.diff            the exact unified diff from with/ to without/
    removed.txt            the removed text, byte for byte
    rule.json              selector, lines, characters, tokens, digests of the text and of both trees
    proposal.json          the draft proposal, unregistered
```

Tokens are characters / 4, rounded up, as `trigger.py screen` counts them: an approximation, not any host's
tokenizer. The tree digests are the ones the adapter records for an installed skill (`capture.skills[].sha256`):
compare them to confirm each run installed the copy its arm names.

## The proposal

```json
{
  "schema_version": 1,
  "decision": "change",
  "reason": "Rule on trial: the item 'where the user saw' in SKILL.md of verify-fix (lines 14-16, ~19 tokens). …",
  "lessons": [],
  "retest": {"threshold": "…", "if_better": "Keep the rule", "if_same": "Delete the rule",
             "if_worse": "Delete the rule and keep the cases it regressed"},
  "decision_rule": {
    "skill": "verify-fix", "surface": "body", "held_out": "all", "roles": "rule",
    "ablation": {"file": "SKILL.md", "selector": {"item": "where the user saw"}, "sha256": "…",
                 "lines": [14, 16], "chars": 76, "tokens": 19, "with_sha256": "…", "without_sha256": "…"}
  }
}
```

A decision rule with `"roles": "rule"` must carry `ablation` with the `file` inside the skill, the `selector` (one
of the five, as given) and the `sha256` of the removed text; `lines`, `chars`, `tokens`, `with_sha256` and
`without_sha256` are optional. Any other role refuses `ablation`. Like an external skill on trial, the proposal
needs no lessons: it adds no instruction. `surface` is `body` for `SKILL.md`, else the file's path. Edit `reason`
and `held_out` before registering; editing after registration makes it a new, unregistered proposal.

## Run it

1. **Register every arm** with `evaluate.py register --proposal <ablation>/rules/<n>/proposal.json`, before any
   run.
2. **Run the skill with the rule once**, installing `<ablation>/with/<skill>` with the adapter's `--skill`. One run
   serves every arm registered before it started.
3. **Run each arm's copy without the rule twice**, installing `<ablation>/rules/<n>/without/<skill>`: the second
   run is that arm's [noise floor](scoring.md#noise-floor).
4. **Extract, judge and score** every run, the judge blind to the arm ([blind.py](../scripts/blind.py)).
5. **Compare** each arm: `evaluate.py compare --baseline <without> --candidate <with> --noise-baseline
   <without-again> --proposal <ablation>/rules/<n>/proposal.json`.

`ablate.py` prints these commands with every path filled in. Use a suite whose cases exercise what the rule is
about, with fixtures and checks; cases the rule never touches only add noise.

## Read the verdict

| Verdict | Action | Means |
|---|---|---|
| `adopt` | keep the rule | With the rule, outcome rose beyond the floor, or, with outcome level, wall time or tokens fell beyond it. |
| `keep` | delete the rule | The rule cleared no gate, or a case regressed with it, or it made runs slower or costlier beyond the floor. |
| `undecidable` | no decision | Too few paired cases, no noise baseline, a missing case or a floor too thin. Nothing is deleted. |

The verdict is recorded in the [ledger](scoring.md#experiment-ledger), which lists the rule beside its proposal.
Deleting is the owner's edit: apply `change.diff` to the real skill (`git -C <skill> apply
<ablation>/rules/<n>/change.diff`) on a branch, and only after `delete the rule`. When the incumbent already
passes at or above the headroom level, the outcome gate is skipped and the rule can earn its place only by saving
time or tokens.

Several arms compared against one with-rule run are several tests: across many rules, a few will clear a gate by
chance. Retest a surprising `keep the rule` before relying on it.

## Evidence and limits

- **Tested with stand-ins:** every selector, its refusals, the diff and token count, storage refusal, proposal
  validation and the three verdicts on synthetic reports. No hosted model run has been observed.
- **Inferences, not published thresholds:** the ordered gates and defaults are the owner's, as in the
  [decision rule](scoring.md#decision-rule); the token estimate is an approximation.
- **Not handled:** Setext headings (underlined with `=` or `-`), HTML blocks and tables as units: use `--lines`.
