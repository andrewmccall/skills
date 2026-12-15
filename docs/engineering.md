# Auto Drew installation

First install the entry skills through the skills CLI:

```sh
npx skills@1.10.1 add andrewmccall/skills --agent claude-code codex github-copilot --skill auto-drew auto-drew-setup agent-eval --yes
```

Name only the agents you use. Each agent reads its own skill directory, so a skill
installed for Codex alone is invisible to Claude Code. `skills@1.10.1` pins the CLI to
`CLI_VERSION` in `setup.py`; `andrewmccall/skills` is unpinned and tracks `main`.

Then invoke `auto-drew-setup` by name (`/auto-drew-setup` in Claude Code and
Copilot CLI, `$auto-drew-setup` in Codex); it is explicit-only. It asks whether to
install locally for the current project or globally for all projects, unless you
already chose a scope. Setup installs the upstream skills `auto-drew` and
`agent-eval` route to, such as `tdd`, `how` and `diagram-design`, plus the
skills those declare they need, such as `code-review` for `tdd`. Each
comes from the commit recorded in the [upstream lock](#the-upstream-lock). Setup
then checks the installed files against the lock and that each routed skill is
readable at `../<name>/SKILL.md` from the installed `auto-drew`. It also registers an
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
host (`claude-code`, `codex`, `github-copilot`), and `--dry-run` shows the pinned commands
without installing. Run `--help` for the other options.

## The upstream lock

[`upstreams.lock.json`](../skills/engineering/auto-drew-setup/upstreams.lock.json)
records, for [Matt Pocock's skills](https://github.com/mattpocock/skills),
[Poteto's pstack mirror](https://github.com/backnotprop/pstack) and
[Cathryn Lavery's Diagram Design](https://github.com/cathrynlavery/diagram-design),
the reviewed commit and the skills installed from it. Each skill carries the
CLI's folder hash (the Git tree of its folder, as the global CLI lock records it)
and the CLI's content hash of its files (as a project `skills-lock.json` records
it). `install` runs `npx skills@<version> add <owner/repo>@<commit>` for each
source, then fails if the CLI recorded another commit or hash or the files on disk
differ from the lock. The CLI version is `CLI_VERSION` in `setup.py`, its only
place; review the CLI changelog before bumping it.

The CLI's own `install --frozen-lockfile` restores only a project
`skills-lock.json`, so it cannot pin a global install; setup verifies against its
own lock in both scopes instead. A skill installed at a pinned commit records that
commit as its ref, so the CLI's `update` keeps it there.

Selection starts from the `../<name>/SKILL.md` routes in `auto-drew` and
`agent-eval`. Auto Drew's `## Principles` index routes every pstack
`principle-*` leaf, one line each, grouped as pstack groups them, so every
principle is locked and installed and `install --prune` never removes one.
`update` refuses an upstream that ships a principle the index does not route,
and validation fails when the index and the locked principles differ. A selected skill declares a need with a `../<name>/SKILL.md`
link, a skill name in backticks, `**name** skill` or `**name** principle skill`,
or `Skill tool with "name"`; plain prose that happens to match a skill name does
not count. Competing top-level modes (`poteto-mode`, `figure-it-out`, the
upstream setup skills) are never installed. `show-me-your-work` is routed for
long or unattended work; its cross-model review sends the run transcript to
another vendor's model, so Auto Drew runs that review only with the user's
consent. A skill keeps the source it is locked to when two sources ship the
same name (`tdd`).

## Updating

An update is a review:

```sh
bash /installed/auto-drew-setup/scripts/setup.sh update [--patch]
```

It clones each upstream at HEAD, reselects, and prints per source the locked and
new commits, each changed skill with `git diff --stat` (`--patch` adds the full
diff), each added skill with the skill that needs it, and each dropped one. It
installs nothing and leaves the lock alone. After review, `update --accept`
writes the new commits and hashes, and `install` with your scope applies them.
Run the accept in a checkout and open a PR to change the lock everyone installs;
accepting in an installed copy changes only that copy until the entry skills are
next updated. To add a source, add `"owner/repo": {"commit": null, "skills": {}}`
to the lock and run `update`.

`update --pinned` reselects at the locked commits instead of HEAD. It can only
drop a skill no longer routed or needed, or add one the locked commit already
ships; no upstream change comes with it. Use it after a route change when the
upstream diff has not been reviewed.

`install` reports skills from the locked sources that the lock no longer selects
and leaves them installed; `install --prune` removes them.

To update everything, rerun the two install commands: the CLI `add` of the entry
skills (they track `main`; this repository has no release tags) in the matching
scope, then `auto-drew-setup`, which installs whatever lock `main` now carries.

### Weekly upstream watch

`.github/workflows/upstream-watch.yml` runs every Monday and on demand. It runs
`scripts/upstream-watch.py`, which calls setup's own survey (the code behind
`update`) against `main`'s lock. When no source moved it writes one line to the
job summary and opens nothing. When any moved, it keeps one rolling PR on the
`upstream-watch` branch, created or updated in place, carrying the `update
--accept` lock change and the regenerated package. The PR body shows, per source,
the old and new commits with a compare link; each locked skill that changed, with
its files, line counts and a `SKILL.md` diff excerpt; skills added to or dropped
from the lock; skills new upstream that the lock does not select, with their
descriptions; skills removed or renamed upstream; and any skills CLI release
newer than `CLI_VERSION`.

A new upstream `principle-*`, or a routed skill no source ships any more (removed
or renamed), still opens the PR. Its body starts with a caution naming the
auto-drew index or route change needed, and its lock carries `"blocked"`, which
validation rejects and `install` refuses, so the checks stay red until someone
changes the routes on the branch and reruns `setup.sh update --accept` (which
drops the marker) and the package script.

Upstream content is data: the job clones the sources and runs none of their
code, and upstream text (paths, diffs, descriptions) reaches the PR body only in
code fences longer than any backtick run inside it. The job's token has
`contents: write` (push the branch), `pull-requests: write` (the PR) and
`actions: write`. A push or PR made with `GITHUB_TOKEN` starts no workflow, so
the job dispatches `engineering.yml` on the branch with `workflow_dispatch`, the
event that token may start, and the PR's checks are that run. Creating the PR
needs the repository setting *Allow GitHub Actions to create and approve pull
requests*.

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
A project's own `verify-<app>` skill drives that entry point when it has one;
pstack's `create-verification-skill` writes one when the app has no scripted
way to drive it, and `maintain-verification-skill` corrects it when a mapped
feature changes or its steps fail. `tdd` is reserved for narrow edges, rules or algorithms that path cannot reach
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
at its locked commit through the skills CLI. Customization adds an editable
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
npx skills@1.10.1 add andrewmccall/skills --agent claude-code codex github-copilot --skill qa --yes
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
python3 skills/engineering/agent-eval/scripts/evaluate.py \
  --suite evals/engineering/suites/scenarios.json validate
python3 skills/engineering/agent-eval/scripts/evaluate.py \
  --suite evals/engineering/suites/scenarios.json score \
  --observations evals/engineering/suites/contract.jsonl \
  --report /tmp/engineering-contract.md --strict
```

The scorer finds Auto Drew's profile, and with it the capability catalogue, at
`skills/engineering/auto-drew/eval/`, as it would beside an installed copy.

Commit canonical changes and their generated marketplace copies together. CI
checks package equality and the scorer's contract; it does not fetch
upstream sources or measure real-agent performance. Synthetic fixture success is
scorer validation. Recorded task outcomes and session evidence are needed to claim actual
routing improvement.

## Review sessions and improve the harness

Keep one Markdown TODO per task across its sessions. Multiple TODOs may share a
session; pick the matching goal, preserve uncleared files and use a separate task
ID for unrelated work. Auto Drew updates/checkpoints at useful work boundaries.
Its `task.py` retains versions and session links under `~/.agent/auto-drew/`;
`agent-eval` imports the selected task with `session.py --history <path>`.
Both scripts read Codex sessions (`--format rollout` or `exec`), Claude Code
transcripts (`--format claude`) and Copilot CLI event logs (`--format copilot`).
The Copilot reader follows files Copilot CLI 1.0.125 wrote in its offline mode in
December 2026 and has not been run with a hosted model. Missing old checkpoints
or session files remain explicit coverage gaps.
Use saved sessions for detailed history and Git references for recoverable code;
the TODO alone cannot recreate every action or earlier dirty code.

Invoke `$agent-eval` to run the bundled extraction/scoring scripts and, when the
evidence earns it, its own
[improvement method](../skills/engineering/agent-eval/references/improvement.md).
`agent-eval` is a generic evaluator: Auto Drew's
[profile](../skills/engineering/auto-drew/eval/guide.md) gives it the capability
catalogue, the store and the review notes, and another bundle or a project adds
its own the [same way](../skills/engineering/agent-eval/references/profiles.md).
To grow a suite from real sessions, follow its [intake guide](../skills/engineering/agent-eval/references/intake.md);
to run the proposal-only weekly cycle, its [schedule guide](../skills/engineering/agent-eval/references/schedule.md).
Review artifacts live in `~/.agent/auto-drew/`, grouped
by project (a Git worktree files under its main checkout), task and run, with an
explicit path override. Follow [Evaluate real sessions](../skills/engineering/agent-eval/references/session-review.md)
to extract public evidence offline, judge a task-specific rubric, generate a report
and attribute observed friction to the layer that failed. Criteria carry a kind (intent, destination
or proxy) so a merged-and-green proxy pass cannot hide a missed intent; `rework.py`
rescores a task N days after merge from later fixes. Test a proposed harness change
on paired tasks before claiming improvement, with the judge blind to the variant
(`blind.py`) and each run's isolation and rubric exposure stated. Routine trace
calls are not required.

An installation that still has `auto-drew-eval` keeps the old copy until it is
removed; setup prints the `skills remove` command when it finds one.

If you installed the former `setup-auto-drew`, use the skills CLI to remove that
old name in the matching project/global scope and add `auto-drew-setup`. Inspect
local edits before removal; keep one setup entry in discovery.
