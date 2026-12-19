# Leave no residue

The next agent reads and copies what you leave in a project. A copy taken from
a session can carry secrets and the host's own prompt.

## Storage and cleanup

- **Before you write a file beside the deliverable, name its reader:** the
  deliverable, the Done block's evidence or a named review. With none, keep it
  in context or the host's scratch directory.
- **Match the place to the lifetime.** Deliverables and the records the
  repository requires go in the repository. Task state stays in the task
  folder and may be committed with the work: evals read it from branches. Logs
  and long-run output stay out of commits; session copies, captures and review
  packets go in the private store, never the repository.
- **Record the finding, not the capture.** Write what a capture showed, with
  the host version and date; keep the raw request or transcript private.
- **Stores never expire.** When `scripts/task.py` notes a pile-up, suggest an
  agent-eval review of the unevaluated tasks, then clean up what it no longer
  needs once the human agrees.
- **Before a handoff or report, remove only what you created** that nothing
  delivers or cites: scratch files, worktrees, branches, stashes, and the
  commands and watchers you started. Leave others' work and logs another skill
  keeps append-only. Evidence the Done block cites stays; check it survives.
  `scripts/task.py --residue` lists candidates.
- **After a delegate hands back,** run `task.py --residue` and remove only what
  it left that nothing delivers or cites.

## Instructions and Markdown

- **Before adding a rule, note, doc or report, place it as high as it can go:**
  code and API shape, then types, lints, tests and CI, then instructions, then
  review comments.
- **A rule whose value is doubtful,** because no failure needed it or it bore on
  nothing in the task, is ablated (agent-eval's `references/ablation.md`) or
  deleted.
- **Markdown that restates code, configuration or another file is residue.**
  Link to the source and delete the copy.
