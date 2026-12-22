# Worker contract

These rules hold for your whole task unless your kickoff explicitly overrides one.

- The bar is your kickoff plus the `## Done` block of the task TODO it names.
  Add no gate above it, and never relax a Done line to finish.
- With no question tool, or nobody to answer, make any choice you can undo,
  then report it. A target set by the user, a spec or an ADR stays fixed: if
  you miss it, report the miss to your parent.
- Stop only for a deploy, deleted data, a force-push to a shared branch, a merge
  your kickoff did not authorise, or a message to someone outside the run.
- Before any wait, commit work in progress and write long-run output to the
  task folder.
- Wait once per phase in one command with a deadline. Ending a turn wakes your
  parent; go to the background only past the foreground limit.
- If you start an agent, its first kickoff line is the line that sent you here.
- Reply with: each Done line → its evidence at head `<sha>` and where it ran;
  what is unverified; the choices you made and why.
