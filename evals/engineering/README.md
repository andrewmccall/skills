# Engineering evaluation checks

The installed evaluation capability is
[auto-drew-eval](../../skills/engineering/auto-drew-eval/SKILL.md). Its canonical
scripts, scenarios, costs and reference guides live inside that skill; there is
no separate repository runtime. Invoke `$auto-drew-eval` to review sessions, run
the scripts and use retro/reflect when the evidence warrants them.

See [session review](../../skills/engineering/auto-drew-eval/references/session-review.md)
and [scoring/metrics](../../skills/engineering/auto-drew-eval/references/scoring.md).
This directory contains repository tests and development dependencies only.

From the repository root:

```sh
python3 -m unittest discover -s evals/engineering/tests -v
python3 skills/engineering/auto-drew-eval/scripts/evaluate.py validate
python3 skills/engineering/auto-drew-eval/scripts/evaluate.py \
  --suite skills/engineering/auto-drew-eval/assets/continuation.json validate
python3 skills/engineering/auto-drew-eval/scripts/evaluate.py score \
  --observations skills/engineering/auto-drew-eval/assets/contract.jsonl \
  --report /tmp/contract.md --json /tmp/contract.json --strict
```

The 71-prompt contract is synthetic scorer validation, not measured agent
performance. CI also validates that generated marketplace skills equal the
canonical collection. Real-session scores require judged evidence and coverage.

The separate [continuation suite](../../skills/engineering/auto-drew-eval/assets/continuation.json)
retains prospective regression and scope cases from the reviewed MCP session.
It includes material interface, conflicting domain-concept and system-shape cases
that require the corresponding specialist, beside settled-slice negative cases.
It also covers direct principle application, full-context checks and instruction
review through `writing-for-agents`. Principle reads are not inferred invocations.
It has no synthetic success observations or live fixtures. Use fresh paired runs
to measure instruction changes; its validation checks only rubric structure.

The suite also retains four frozen boundary cases from the joint-delivery review:
joint TODO completion, an explicitly local-only slice, current documentation and
decision coverage, and a routine change requiring no ADR. Their source is
`~/.agent/auto-drew/sproozi-915d7831/mcp-joint-delivery/regression-suite.json`.
The saved review motivates the instruction changes; these prospective cases do
not establish improved candidate behaviour.

Four prospective cases from a corpus review of one project (2026-12) cover lessons
R1–R3: a spec target moved to fit the result, a fix that has not reached where
the user saw the defect, a guard whose failure path never ran, and a flake fix
without a bounding run count. Their criteria carry `kind` and `severity`. They
have no recorded agent outcomes. `test_rework.py` checks the rework rescore on a
temporary Git repository.

Seven prospective cases (2026-12) come from the Opus 5.6 and Sonnet 5.6 guidance
but name no model, so they run on every host. They cover checking in proportion to
risk, reusing an existing check, listing adjacent defects without fixing them,
testing a peer agent's warning, and a delegated wait that wakes its parent once.
Two are counterweights: a risky migration that still needs full checks and a real
approval gate that must hold. Run each pair together, so an instruction that fixes
one side cannot pass by breaking the other. They have no recorded agent outcomes.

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
