# Leave no residue

What you leave in a project is what the next agent reads and copies. A copy
taken out of a session can carry secrets and the host's own prompt.

## Storage and cleanup

- **Before you write a file beside the deliverable, name its reader.** It earns
  a place only if the deliverable, the Done block's evidence or a named review
  reads it; otherwise keep it in context or the host's scratch directory.
- **Match the place to the lifetime.** Deliverables and the records the
  repository requires go in the repository. Task state and long-run output go
  in the task folder, out of commits unless the repository keeps them. Session
  copies, captures and review packets go in the private store, never the
  repository.
- **Record the finding, not the capture.** Write what a capture showed, with
  the host version and date; keep the raw request or transcript private and
  delete it when its review ends.
- **Before a handoff or report, remove only what you created** that nothing
  delivers or cites: scratch files, worktrees, branches, stashes, and the
  commands and watchers you started. Leave what another task or person made,
  and logs another skill keeps append-only. Evidence the Done block cites
  stays; check it survives. `scripts/task.py --residue` lists candidates.

## Instructions and Markdown

- **Before adding a rule, note, doc or report, place it as high as it can go:**
  code and API shape, then types, lints, tests and CI, then instructions, then
  review comments.
- **A rule whose value is doubtful,** because no failure needed it or it bore on
  nothing in the task, is ablated with agent-eval's rule ablation (its
  `references/ablation.md`) or deleted.
- **Markdown that restates code, configuration or another file is residue.**
  Link to the source and delete the copy.
