---
name: auto-drew-setup
description: Set up or update Auto Drew's engineering skills, upstream specialists and per-host worker agents with the skills CLI.
disable-model-invocation: true
---

# Set up Auto Drew

The user first installs the entry skills with the skills CLI, then invokes this
skill. Ask whether setup should be **local to this project** or **global for all
projects**, unless their current request or prior answer already specifies scope.
Use the current project for a local setup unless another path is supplied. Carry
the same choice into updates; scope is the user's decision.

Run the bundled [setup.sh](scripts/setup.sh) by its absolute discovered path:

```sh
bash /installed/auto-drew-setup/scripts/setup.sh install --project /project
bash /installed/auto-drew-setup/scripts/setup.sh install --global
```

Use `update` instead of `install` for refresh. Both use targeted
`npx skills@latest add` commands to refresh this bundle and add newly discovered dependencies.
`@latest` selects the CLI version; installed skills refresh only when an add or
update command runs. The target agent defaults to the running host, found from the
nearest Claude Code, Codex or Copilot CLI process; with no host found the script
stops. Pass `--agent claude-code`, `codex` or `github-copilot`, repeating it to
install for several at once, and `--source /persistent/skills-checkout` when
developing the authored collection locally. `--dry-run` discovers and prints the commands
without changing installation. The script also asks local/global when a person
runs it interactively without a scope flag. Agent runs should pass the chosen flag.

The script inspects current upstream skill instructions and references, installs
the selected specialists, including `diagram-design` from
`cathrynlavery/diagram-design`, every current pstack `principle-*` leaf and discovered
support through the CLI, then verifies the scoped installed list and that every
skill `auto-drew` and `auto-drew-eval` route to is readable at `../<name>/SKILL.md`
from them. It then writes an `auto-drew-worker` agent where the host registers
custom agents (Claude Code and Copilot CLI preload `auto-drew` through `skills:`;
Codex instructions read it), and leaves alone a same-named file it did not write.
It notes installed skills whose explicit-only mark the host cannot see. CLI-owned locations and metadata remain authoritative. There is no second
installation database or maintained transitive dependency list.

Use the script's failure output to investigate missing names or upstream changes;
review the affected upstream instructions before changing selection. Upstream
skills stay unchanged. Keep competing top-level modes outside this bundle and
preserve unrelated installations. An update refreshes selected skill contents;
inspect known local edits before replacing them.

Report the chosen scope, installed principle/support counts, worker agent paths
and any verification gaps. Suggest `auto-drew` in a fresh task. Installation provides context; the
task still earns its actual routing.
