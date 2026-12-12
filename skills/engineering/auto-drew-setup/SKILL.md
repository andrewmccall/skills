---
name: auto-drew-setup
description: Set up or update Auto Drew's engineering skills, upstream specialists and per-host worker agents with the skills CLI.
disable-model-invocation: true
---

# Set up Auto Drew

The user first installs the entry skills (`auto-drew`, `auto-drew-setup`,
`agent-eval`) with the skills CLI, then invokes this skill. Ask whether setup
should be **local to this project** or **global for all projects**, unless their
current request or prior answer already specifies scope. Use the current project
for a local setup unless another path is supplied. Scope is the user's decision.

Run the bundled [setup.sh](scripts/setup.sh) by its absolute discovered path:

```sh
bash /installed/auto-drew-setup/scripts/setup.sh install --project /project
bash /installed/auto-drew-setup/scripts/setup.sh install --global
```

`install` installs the upstream skills recorded in
[upstreams.lock.json](upstreams.lock.json): the skills `auto-drew` and
`agent-eval` route to by path, plus the skills those declare they need, each at
its locked commit, through a pinned skills CLI version. It never moves past the lock. It then
checks every installed skill against the lock (the CLI's recorded commit and folder
hash, and a content hash of the files on disk) and fails on any mismatch, checks
that each route is readable at `../<name>/SKILL.md`, and writes an
`auto-drew-worker` agent where the host registers custom agents (Claude Code and
Copilot CLI preload `auto-drew` through `skills:`; Codex instructions read it). It
leaves alone a same-named agent file it did not write, and notes installed skills
whose explicit-only mark the host cannot see.

The target agent defaults to the running host, found from the nearest Claude Code,
Codex or Copilot CLI process; with no host found the script stops. Pass `--agent
claude-code`, `codex` or `github-copilot`, repeating it to install for several at
once. `--dry-run` prints the commands without running them. The script asks
local/global when a person runs it interactively without a scope flag; agent runs
pass the chosen flag. If the entry skills are missing for a target agent, the
script prints the command that installs them; run it only with the user's consent.

Skills from the locked sources that the lock no longer selects are reported, not
removed. Remove them with `install --prune` only when the user agrees; they may
use them outside Auto Drew. Unrelated installations are never touched.

## Updating

An update is a review, not a refresh:

```sh
bash /installed/auto-drew-setup/scripts/setup.sh update [--patch]
```

It fetches each upstream's current HEAD, reselects the routed skills and their
needs, and prints what changed since the locked commit: changed skills with a diff
summary (`--patch` for the full diff), added skills with the reason, and dropped
ones. It changes nothing, and it stops when an upstream ships a `principle-*`
skill that `auto-drew`'s `## Principles` index does not route; that needs an
index line in a checkout, not an accept. Show the user the result. Only when they accept it, run
`update --accept` to write the new commits and hashes into the lock, then
`install` with their scope. Accepting from an installed copy changes only that
copy; to change the reviewed lock for everyone, accept in a checkout of
`andrewmccall/skills` and open a PR. Update the entry skills themselves with
the skills CLI.

`update --pinned` reselects at the locked commits and takes no upstream change.
Use it when only the routes changed, for example to drop a skill that is no
longer routed, so that the accept carries nothing unreviewed.

Report the chosen scope, the number of locked skills installed, worker agent paths,
any reported or pruned skills and any verification gaps. Suggest `auto-drew` in a
fresh task. Installation provides context; the task still earns its routing.
