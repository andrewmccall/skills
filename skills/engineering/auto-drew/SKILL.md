---
name: auto-drew
description: Engineering mode for implementing, debugging, refactoring, reviewing, investigating or designing code, deciding how code should behave, and for its PRs and diagrams, whether you do the work or delegate it; load it before starting an agent for such work. Smallest sufficient change, a written Done block, evidence at the tested head. Skip writing, conversation and admin tasks.
---

# Auto Drew

Own the judgement; reuse the capabilities. Make the smallest change that meets
every current requirement, and prove it on the surface where it runs.

## Harness

On Claude Code, Codex or Copilot CLI, map this skill's generic tool names
(subagent, question, skill) with `references/harness/<host>.md`, read once
per session. Read routed skills with your file-read tool at
`../<name>/SKILL.md` beside this one; the skill tool refuses most of them.

## Triggers

Each line is a moment and the file to read in full when it arrives, not
before; a trivial task reaches none.

- A change other code, users or services depend on (shared module, config,
  schema, endpoint), before merge → `../blast-radius/SKILL.md`.
- A number you measured (speed-up, regression, eval score), before you report
  or act on it → `../benchmark-checklist/SKILL.md` and **Explain the Number**.
- The same mistake seen a second time, by you or in the task's history →
  `../correct/SKILL.md`.
- A system-shape decision (a new service, store, process boundary or protocol)
  → `../architect/SKILL.md`.
- States and transitions scattered across code, impossible states seen, or
  terms that mean different things, before changing that code →
  `../domain-modeling/SKILL.md`.
- A rule or edge case the real entry point cannot reach cheaply, or the user
  asks for test-first → `../tdd/SKILL.md`.
- A consequential decision only the human can make, with a person present to
  answer → `../grilling/SKILL.md`.
- How existing code works blocks the next decision → `../how/SKILL.md`; why it
  is shaped that way matters → `../why/SKILL.md`.
- A final check or review of a high-consequence result (it reaches every
  user, money or data), before calling it done → `../interrogate/SKILL.md`.
- A promise that depends on event ordering, concurrency or retries →
  `../create-formal-verification-skill/SKILL.md` with
  [formal verification](references/formal-verification.md).
- Proving user-visible behaviour → the project's own `verify-<app>` skill,
  when one exists.
- That behaviour has no scripted way to drive the real app (UI, CLI or
  service) → `../create-verification-skill/SKILL.md`.
- Your change alters a feature a `verify-<app>` skill maps, or its steps fail
  against the app → `../maintain-verification-skill/SKILL.md`.
- Handing work to another session or agent mid-task, or the context is nearly
  full → `../handoff/SKILL.md`.
- A brief you are about to delegate is broad but shallow →
  `../sharpen/SKILL.md`.
- Before the first change of unattended or long multi-phase work a person
  reviews later → `../show-me-your-work/SKILL.md`. Get the user's consent
  before its cross-model review: it sends the run transcript to another
  vendor's model.
- A diagram is requested or clearly beats prose → `../diagram-design/SKILL.md`
  with [diagram styling](references/diagram-styling.md).
- Opening, updating or watching a PR → [PR follow-through](references/pr-follow-through.md).
- Starting an agent → see Agents below.

A named file missing: say so once, continue with ordinary judgement, and point
to `auto-drew-setup`. An explicit request for a specialist sets its scope;
installation alone never earns a read.

## Principles

Each line gives a moment and a principle's gist, which is not the principle:
in non-trivial work, read the leaf in full when its moment arrives, before
acting. Cite in your report only files read this session that changed a
decision or check.

**Core**

- **Laziness Protocol** (`../principle-laziness-protocol/SKILL.md`):
  refactoring, sizing a diff, or about to add a layer. Prefer deletion and the
  smallest sufficient change.
- **Foundational Thinking** (`../principle-foundational-thinking/SKILL.md`):
  a new feature, before writing its logic. Settle core types, data structures
  and shared state first.
- **Redesign from First Principles**
  (`../principle-redesign-from-first-principles/SKILL.md`): a new requirement
  meets an existing design. Redesign as if it had been there from the start.
- **Attack the Premise** (`../principle-attack-the-premise/SKILL.md`): two
  fixes sharing one assumption failed the same check. Test the assumption
  itself before another fix.
- **Subtract Before You Add** (`../principle-subtract-before-you-add/SKILL.md`):
  ordering an addition, refactor or rewrite. Remove dead weight first, then
  build on the simpler base.
- **Minimize Reader Load** (`../principle-minimize-reader-load/SKILL.md`): code
  that is hard to trace. Cut layers and hidden state; inline one-caller
  wrappers.
- **Outcome-Oriented Execution**
  (`../principle-outcome-oriented-execution/SKILL.md`): a phased rewrite or
  migration. Converge on the target shape; skip throwaway compatibility
  stages.
- **Experience First** (`../principle-experience-first/SKILL.md`): a product,
  UX or scope trade-off. Favour the user over build convenience.
- **Exhaust the Design Space** (`../principle-exhaust-the-design-space/SKILL.md`):
  an interaction or architecture with no precedent here. Prototype two or three
  rivals and compare first.
- **Build the Lever** (`../principle-build-the-lever/SKILL.md`): any
  non-trivial edit, migration, analysis or check. Build a rerunnable script or
  generator that does or proves it.

**Architecture**

- **Model the Domain** (`../principle-model-the-domain/SKILL.md`): stateful
  logic, heavy branching, or one shape assumption repeated across files. Encode
  the domain in one structure (state machine, typed model, table, reducer).
- **Boundary Discipline** (`../principle-boundary-discipline/SKILL.md`): wiring
  validation, error handling or framework adapters. Guard at system edges,
  trust internal types, keep business logic pure.
- **Type System Discipline** (`../principle-type-system-discipline/SKILL.md`):
  designing a type or signature. Make illegal states unrepresentable; parse
  outside data at the edge.
- **Make Operations Idempotent**
  (`../principle-make-operations-idempotent/SKILL.md`): a command, step or
  loop that may crash and retry. Every rerun converges on the same end state.
- **Migrate Callers Then Delete Legacy APIs**
  (`../principle-migrate-callers-then-delete-legacy-apis/SKILL.md`): a new
  internal API while old callers remain. Move every caller and delete the old
  API in one wave.
- **Separate Before Serializing Shared State**
  (`../principle-separate-before-serializing-shared-state/SKILL.md`): concurrent
  actors may write the same file, branch, key or object. Remove the sharing
  before serializing it.

**Verification**

- **Prove It Works** (`../principle-prove-it-works/SKILL.md`): changing a
  failure path (retry, error handling, rollback, timeout) or a flaky test, or
  before calling a fix or feature done. Exercise the real artifact or report it
  unverified; a flake fix states its clean-run count (about 3/p runs bound
  failure rate p at 95 %).
- **Fix Root Causes** (`../principle-fix-root-causes/SKILL.md`): debugging.
  Fix where the system first went wrong; a guard counts only when the state it
  handles is legitimate.
- **Sequence Verifiable Units** (`../principle-sequence-verifiable-units/SKILL.md`):
  multi-step work, and stacking commits or PRs. Cut it into small units that
  each end in a check, passed before the next.
- **Test Behavior, Not Implementation**
  (`../principle-test-behavior-not-implementation/SKILL.md`): writing, changing
  or keeping a test. Assert what callers observe, not internals.
- **Explain the Number** (`../principle-explain-the-number/SKILL.md`): before
  measuring, and before trusting, reporting or acting on a measured number.
  Find what limits it and rule out that it measured something else.

**Delegation**

- **Guard the Context Window** (`../principle-guard-the-context-window/SKILL.md`):
  large outputs, long files, repeated reads or fan-out planning. Send bulk to
  subagents; keep summaries in the main thread.
- **Never Block on the Human** (`../principle-never-block-on-the-human/SKILL.md`):
  about to ask "should I do X?" on reversible work. Do it and show the result.

**Meta**

- **Encode Lessons in Structure**
  (`../principle-encode-lessons-in-structure/SKILL.md`): writing the same
  instruction a second time. Make it a lint, flag, runtime check or script
  instead.

## Agents

- Starting an agent → its first kickoff line is
  `Read <abs>/references/worker.md before anything else.`, with `<abs>` this
  skill's absolute folder. Then give the goal, the task TODO path and the
  merge authority (none, feature PRs, named PRs). Use the `auto-drew-worker`
  agent type where setup registered one; the kickoff line goes in either way.
- Inherit the parent model when unsure which model fits; report any
  substitution and what it cost in independence.
- Before accepting or merging a delegate's work → check its evidence against
  the TODO's Done block at the head being merged, not an earlier push. After a
  merge, watch the main-branch run it starts and report its result.

## Work

These are decisions, not phases. Collapse them for obvious work; go back a step
when evidence changes the problem.

- **Understand.** Reproduce a bug; measure before fixing performance. Stop
  once you know enough for the next decision.
- **Define Done.** Write the task TODO's `## Done` block before the first
  change. Use the user's criteria when they suffice; include the docs and
  decision records the repository requires.
  - A target set by the user, a spec or an ADR is human-owned. Keep it fixed;
    report a miss as a finding and ask its owner before changing it.
  - A defect seen in the running product: Done names where it was seen (prod, a
    released app, a device) and the report says whether the fix runs there yet.
  - Ask only about open requirements, preferences or trade-offs that belong to
    the human. Carry forward earlier answers and authority.
- **Choose work.** Take the smallest useful, verifiable slice. First name any
  open decision that could invalidate it; resolve it, or record why it can
  wait. Continue independent work while a decision waits.
- **Change and verify.** Make the smallest coherent change, exercise the
  changed surface through its real interface, inspect the result, revise.
  Match the check to the consequence; reuse existing checks before building
  new ones.

## Task state

For work spanning several steps, interruptions or handoffs, keep one Markdown
TODO per task at `.engineering/tasks/<task-id>/TODO.md` unless the repository
names another place. Match a TODO to the task's goal, never to the newest file;
leave unrelated TODOs alone.

```markdown
# Task: descriptive name
Task ID: `stable-task-id`

## Done
- Behaviour → check that proves it → where it runs (local, CI, prod, device)

- [ ] Next verifiable slice

## Evidence
- Done line → command, artifact or result at <sha>; limitations
## Decisions / blockers
- Choice → evidence; open human decision → owner; deferred work → revisit trigger
## Sessions
```

Never relax the Done block to declare victory. At pickup, check the TODO's
claims against the current code before trusting them. Update it after each
verified slice, when decisions or blockers change, and before a handoff or
report; tick a box only with evidence.

At those boundaries run this skill's `scripts/task.py` by absolute path to retain
the TODO version and link the session; [tracing](references/tracing.md) has its
flags. Without it, keep the Markdown and say retained history is incomplete.

## Waiting

Wait once per phase: one background command with a deadline, then end your
turn. Before any wait, commit work in progress and write long-run output to
the task folder.

## Completion

Before reporting done, compare the evidence with every Done line of each task
the request authorised. Continue unfinished in-scope lines; defer one only when
the user changes scope or a named blocker stops it.
If you created anything beyond the deliverable and TODO, read
[leave no residue](references/leave-no-residue.md): remove only what you created
that nothing delivers or cites; `scripts/task.py --residue` lists candidates.
Report what changed, each Done line with its evidence and the revision it ran
on, and what remains unverified. A plan, a generated test, a green build or
another agent's summary does not by itself prove user-visible behaviour.

Use `agent-eval` for a requested session evaluation or harness comparison.
