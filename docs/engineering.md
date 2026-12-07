# Auto Drew installation

First install the entry skills through the skills CLI:

```sh
npx skills@latest add andrewmccall/skills --agent claude-code codex github-copilot --skill auto-drew auto-drew-setup auto-drew-eval --yes
```

Name only the agents you use. Each agent reads its own skill directory, so a skill
installed for Codex alone is invisible to Claude Code.

Then invoke `auto-drew-setup` by name (`/auto-drew-setup` in Claude Code and
Copilot CLI, `$auto-drew-setup` in Codex); it is explicit-only. It asks whether to
install locally for the current project or globally for all projects, unless you
already chose a scope. Setup installs the engineering specialists including
`diagram-design`, all current Poteto principle skills and support such as
`writing-for-agents`, then verifies that each routed skill is readable at
`../<name>/SKILL.md` from the installed `auto-drew`. It also registers an
`auto-drew-worker` agent for each host: `~/.claude/agents/` (Claude Code),
`$CODEX_HOME/agents/` (Codex) and `$COPILOT_HOME/agents/` (Copilot CLI), or
`.claude/agents/`, `.codex/agents/` and `.github/agents/` for a project. Setup
targets the host it runs in, found from the nearest host process; pass `--agent`
once per host to cover several, and always when running it from a plain shell.
The initial CLI command installs locally; add `--global` if you want the entry
skills themselves available everywhere before invoking setup.

The marketplace package provides the same entry skills and bundled setup script.
When using the CLI from a local checkout, replace `andrewmccall/skills` with the
checkout path. Use the same persistent checkout as the script's `--source` during
local development.

You can also run the script directly. Use the installed skill's actual path:

```sh
bash /installed/auto-drew-setup/scripts/setup.sh install --project /path/to/project
bash /installed/auto-drew-setup/scripts/setup.sh install --global
```

Without a scope flag, an interactive run asks local or global and defaults to the
current project. Non-interactive runs require a scope flag. `--agent` selects the
host (`claude-code`, `codex`, `github-copilot`), and `--dry-run` shows the discovered commands
without installing. Run `--help` for source overrides and other options.

## Updating

Invoke `$auto-drew-setup` and request an update, or run the same script with
`update` and your chosen scope:

```sh
bash /installed/auto-drew-setup/scripts/setup.sh update --project /path/to/project
bash /installed/auto-drew-setup/scripts/setup.sh update --global
```

Each run inspects current upstream sources, discovers every `principle-*` leaf and
follows skill references for support. Both installation and updates reapply the
selected `skills add` commands, refreshing existing contents and adding new
principles or dependencies. Unrelated skills and agents are outside the selection.
Updates replace the selected skill contents, so preserve any local edits first.

`skills@latest` selects the latest CLI release for that invocation. It does not
enable background updates of installed skills. Rerun setup to refresh this bundle
and discover new dependencies, or use `npx skills@latest update diagram-design`
with `--global` or `--project` to refresh just that installed skill.

The script uses [Matt Pocock's skills](https://github.com/mattpocock/skills),
[Poteto's pstack mirror](https://github.com/backnotprop/pstack), and
[Cathryn Lavery's Diagram Design](https://github.com/cathrynlavery/diagram-design).
It installs upstream files unchanged through the skills CLI, which owns installation paths and update
metadata. No additional dependency lock or installation database is maintained.
Competing top-level modes are excluded. Auto Drew reads a routed skill by path
when one of its triggers fires, and a principle leaf when its line in the
`## Principles` index applies: one line per pstack `principle-*` leaf, grouped as
pstack groups them. Validation fails if a principle is linked outside that index
or twice.

## Hosts and agents

Auto Drew names tools generically; one adapter per host in
[references/harness/](../skills/engineering/auto-drew/references/harness/) maps
them for Claude Code, Codex and Copilot CLI. `disable-model-invocation: true` in
`SKILL.md` is the one explicit-only mark; `scripts/host-metadata.py`, run by the
package script, derives Codex's `agents/openai.yaml` policy from it, and
validation fails when the two drift. A parent starting an agent puts
`Read <auto-drew>/references/worker.md before anything else.` first in the
kickoff, using the `auto-drew-worker` agent type where setup registered one.

## Testing and formal verification

End-to-end checks through the real entry point are Auto Drew's evidence of done.
`tdd` is reserved for narrow edges, rules or algorithms that path cannot reach
cheaply, or for explicit test-first requests. When a promise depends on event
ordering, concurrency or retries, pstack's beta `create-formal-verification-skill`
models it, usually in TLA+, and its `statechart` dependency draws the result.
Counterexamples are replayed through the real entry point and kept as end-to-end
regression checks. `maintain-formal-verification-skill` rechecks the model after
covered code changes. The
[model-backed verification reference](../skills/engineering/auto-drew/references/formal-verification.md)
sets the order of evidence.

## Diagram styling

Auto Drew invokes the installed `diagram-design` skill from
`cathrynlavery/diagram-design` to generate diagrams. Setup installs that dependency
through the skills CLI. Customization adds an editable
[Andrew Clean profile](../skills/engineering/auto-drew/assets/diagram-style/profile.md)
with light and dark palettes as input to the upstream workflow, plus an
[andrewmccall.com profile](../skills/engineering/auto-drew/assets/diagram-style/andrewmccall-site.md)
for diagrams published on that site. Existing project branding takes precedence. The
[styling reference](../skills/engineering/auto-drew/references/diagram-styling.md)
explains customization, standalone exports and persistent profile installation.
To preview and tweak the preset from this checkout:

```sh
python3 skills/engineering/auto-drew/scripts/build-diagram-style.py --output /tmp/diagram-preview
```

Add `--profile skills/engineering/auto-drew/assets/diagram-style/andrewmccall-site.md`
to preview the site profile instead.

Open `/tmp/diagram-preview/index.html`. Preview changes are temporary until you
save the profile. Upstream skill updates leave separately saved profiles intact.

## PR follow-through

Auto Drew retains ownership after publishing a PR, through CI, review feedback
and its agreed completion condition. It rechecks the latest revision after every
push and distinguishes ready to merge from merged. Watching beyond a turn uses
the host's supported scheduling tools; the skill alone cannot wake later. See
[PR follow-through](../skills/engineering/auto-drew/references/pr-follow-through.md)
for endpoints, merge authority and watcher lifecycle.

## QA

The [QA lead](../skills/engineering/qa/SKILL.md) selects about five relevant personas
and runs them through the actual app or tool. An optional goal or prompt focuses
their journeys; otherwise, the lead chooses a main task from the product's promises.
Personas include the impatient one, skeptic, cautious one, distracted one, returning
user, power user, junior practitioner and keyboard user. Selection follows the
audience and task: a junior practitioner fits an OSS tool rather than an ordinary
consumer app. See the [persona pool](../skills/engineering/qa/references/personas.md).

Install it independently through the skills CLI, using the agents you need:

```sh
npx skills@latest add andrewmccall/skills --agent claude-code codex github-copilot --skill qa --yes
```

Add `--global` for all projects, or replace the source with the local checkout
while developing. QA is also included in the engineering marketplace package.
Auto Drew setup's selected bundle is unchanged; the CLI command above adds QA.

Example requests:

```text
Use $qa as my QA lead and run relevant personas through this app.
Use $qa with this goal: create an account, plan a trip, and share it with a friend.
Use $qa on this OSS tool, focusing on installation and the first useful command.
```

The lead consolidates evidence into one report: selected personas and outcomes,
prioritized defects and friction, what to fix first, and coverage gaps. These are
agent-driven exploratory tests, not a study of real users. Independent persona
agents use isolated sessions; shared interfaces are driven serially. Fixing defects
follows the task's existing authorization.

## Repository validation

```sh
bash scripts/package-engineering-plugin.sh
python3 scripts/validate-engineering.py
python3 -m unittest discover -s evals/engineering/tests -v
python3 skills/engineering/auto-drew-eval/scripts/evaluate.py validate
python3 skills/engineering/auto-drew-eval/scripts/evaluate.py score \
  --observations skills/engineering/auto-drew-eval/assets/contract.jsonl \
  --report /tmp/engineering-contract.md --strict
```

Commit canonical changes and their generated marketplace copies together. CI
checks package equality and the scorer's contract; it does not install moving
upstream sources or measure real-agent performance. Synthetic fixture success is
scorer validation. Recorded task outcomes and session evidence are needed to claim actual
routing improvement.

## Review sessions and improve the harness

Keep one Markdown TODO per task across its sessions. Multiple TODOs may share a
session; pick the matching goal, preserve uncleared files and use a separate task
ID for unrelated work. Auto Drew updates/checkpoints at useful work boundaries.
Its `task.py` retains versions and session links under `~/.agent/auto-drew/`;
`auto-drew-eval` imports the selected task with `session.py --history <path>`.
Both scripts read Codex sessions (`--format rollout` or `exec`) and Claude Code
transcripts (`--format claude`). Missing old checkpoints or session files remain
explicit coverage gaps.
Use saved sessions for detailed history and Git references for recoverable code;
the TODO alone cannot recreate every action or earlier dirty code.

Invoke `$auto-drew-eval` to run the bundled extraction/scoring scripts and choose
retro/reflect when required. Review artifacts live in `~/.agent/auto-drew/`, grouped
by project (a Git worktree files under its main checkout), task and run, with an
explicit path override. Follow [Evaluate real engineering sessions](../skills/engineering/auto-drew-eval/references/session-review.md)
to extract public evidence offline, judge a task-specific rubric, generate a report
and feed observed friction into retro. Criteria carry a kind (intent, destination
or proxy) so a merged-and-green proxy pass cannot hide a missed intent; `rework.py`
rescores a task N days after merge from later fixes. Test a proposed harness change
on paired tasks before claiming improvement. Routine trace calls are not required.

If you installed the former `setup-auto-drew`, use the skills CLI to remove that
old name in the matching project/global scope and add `auto-drew-setup`. Inspect
local edits before removal; keep one setup entry in discovery.
