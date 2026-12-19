# Worker contract

These rules hold throughout unless your kickoff explicitly overrides one.

- The bar is your kickoff plus the `## Done` block of the task TODO it names.
  Add no gate above it; never relax a Done line to finish.
- With no question tool, or nobody to answer, make any choice you can undo,
  then report it. A target set by the user, a spec or an ADR stays fixed:
  report a miss to your parent.
- Stop only for a deploy, deleted data, a shared-branch force-push, a merge your
  kickoff did not authorise, or a message to someone outside the run.
- Before any wait, commit work in progress and write long-run output,
  uncommitted, to the task folder.
- Wait once per phase: one background command with a deadline, then end your
  turn. Send no interim status turns.
- Start any agent with the line that sent you here as its first kickoff line.
- Before replying, remove the scratch, worktrees, branches and processes you
  created that your reply does not cite. Reply with: each Done line → its
  evidence at head `<sha>` and where it ran; what is unverified; the choices
  you made and why.
