# Reviewing Auto Drew work

What `agent-eval` needs to know about Auto Drew. The evaluator supplies the
method; this guide supplies the specifics. `profile.json` beside it names this
guide, the catalogue and the store, and `agent-eval` finds it at
`../auto-drew/eval/profile.json` when both skills are installed.

## Evidence Auto Drew leaves

- **Task TODO.** One Markdown TODO per task, in the matching repository file or
  `.engineering/tasks/<task-id>/TODO.md`. Its `## Done` block, as first written,
  is the source of the frozen outcome criteria.
- **Task history.** `scripts/task.py` in the `auto-drew` skill retains TODO
  versions and session links at
  `~/.agent/auto-drew/<project-id>/<task-id>/history.jsonl`. Pass that file to
  `session.py --history`; it supplies the project and task identity, so the
  review lands beside the task's history.
- **Worker runs.** A parent that starts an `auto-drew-worker` leaves a child
  session. Add each one with `--session`, or leave the affected coverage false.

History is cooperative: it holds only what was checkpointed. See
[tracing](../references/tracing.md) for its limits.

## Routing and ceremony

[catalogue.json](catalogue.json) lists every capability Auto Drew can route to,
with a relative cost and the nested calls each one supports. It is eval-only:
the operating mode never reads it, and the costs are rough weights, not tokens
or money.

- An application of a `principle-*` skill costs nothing but still needs a
  permitted route. Reading a principle is not an application.
- `writing-for-agents` may be a direct earned route or nested support.
- A capability marked `support_only` needs a parent invocation.
- A task-specific suite names routes from this catalogue. Unlisted routes are
  forbidden, so list the support calls a task can earn under `allowed`.

Routes are diagnostics. Decide on outcomes: a run that skips an expected skill
and still meets every intent and destination criterion has not regressed.

## Frozen suites

Auto Drew's routing contract and continuation cases are not installed with any
skill, so an agent under test cannot read its own rubric from disk. They live in
the skills repository at `evals/engineering/suites/` and need a checkout:

```sh
python3 skills/engineering/agent-eval/scripts/evaluate.py \
  --profile skills/engineering/auto-drew/eval \
  --suite evals/engineering/suites/scenarios.json validate
```

The repository is public. When an adapter runs these suites against a live
agent, block the repository's GitHub hosts for that agent and say so in
`--isolation`.

## Improvement work

`agent-eval` carries its own improvement method. In the catalogue and the frozen
suites, `retro` and `reflect` now name its two steps: `retro` is finding friction
in a reviewed task, and `reflect` is earning a reusable lesson for the
instructions. A review records an application of a step under that name; reading
the method is not an application. The catalogue costs are unchanged.

The upstream skills called `retro` and `reflect` are no longer routed or
installed: the lock dropped them. A copy left by an earlier install is not part
of the bundle (`auto-drew-setup` reports it; `install --prune` removes it): do
not invoke it in place of the steps. `correct` and `writing-for-agents` stay
upstream, are installed by `auto-drew-setup`, and `agent-eval` points to both.

A change to `auto-drew`'s routes needs a new boundary case in the frozen suites
and recorded agent observations before any claim of measured improvement.
