# Skills

A personal repository of small, composable agent skills. It contains writing and engineering collections.

The skills use the open `SKILL.md` format and can be installed with the [`skills` CLI](https://github.com/vercel-labs/skills) into Codex, Claude Code, Cursor and other compatible agents.

## Install with `npx skills`

From the project where you want to use the skills:

```sh
npx skills@1.10.1 add andrewmccall/skills
```

The installer lets you choose which skills to install and which agents should receive them. Include `setup-writing` when installing the writing collection, then invoke it once to add the writing profile to the project.

Install globally instead:

```sh
npx skills@1.10.1 add andrewmccall/skills --global
```

List the available skills without installing:

```sh
npx skills@1.10.1 add andrewmccall/skills --list
```

Install selected writing skills non-interactively for Codex:

```sh
npx skills@1.10.1 add andrewmccall/skills \
  --agent codex \
  --skill setup-writing \
  --skill writing-write \
  --skill writing-impact \
  --skill writing-bullshit \
  --skill writing-elements \
  --skill writing-voice \
  --yes
```

Add `--global` to that command for user-wide installation. The CLI manages each agent's destination.

The version after `skills@` pins the CLI, not these skills: it matches `CLI_VERSION` in
`skills/engineering/auto-drew-setup/scripts/setup.py`. `andrewmccall/skills` itself is installed unpinned, so it
tracks `main`. To update, rerun the same command; for the engineering collection, rerun both of its commands
(the `add` and then `auto-drew-setup`, see [Auto Drew installation](docs/engineering.md)). There are no release tags.

Until this repository is published at `github.com/andrewmccall/skills`, use the local checkout:

```sh
npx skills@1.10.1 add /absolute/path/to/skills
```

See [Installation](docs/installation.md) for scopes, individual skills and local development.

## Install from the Claude Code plugin marketplace

```text
/plugin marketplace add andrewmccall/skills
/plugin install writing@andrewmccall-skills
/plugin install engineering@andrewmccall-skills
```

The manifest is `.claude-plugin/marketplace.json`, and each plugin has a
`.claude-plugin/plugin.json` next to its Codex manifest. See
[Installation](docs/installation.md#claude-code-plugin-marketplace).

## Install from a ChatGPT plugin marketplace

This repository also provides a GitHub-importable marketplace at
`.agents/plugins/marketplace.json`. A workspace owner or administrator can import
`https://github.com/andrewmccall/skills` from **Workspace settings → Plugins → Add
→ Import marketplace**, then make **Writing Skills** available to the appropriate
members. Leave the import path blank because the marketplace manifest is at the
repository root.

The marketplace package contains a generated release copy of the writing skills,
while `skills/writing/` remains the only canonical source used by the `npx skills`
catalogue. Do not edit the packaged copy: GitHub Actions regenerates it whenever the
canonical collection changes.
Marketplace sync checks GitHub for updates daily; it does not update copies
installed previously with `npx skills`. Rerun the `npx skills@1.10.1 add` command in each
CLI-installed project or global installation when you want those copies to receive
repository changes.

Plugin and skill availability can vary by ChatGPT plan, workspace role and surface.
The plugin has no connected apps or MCP servers, so it is intended to remain usable
where skills are supported rather than being desktop-only.

## Collections

### Writing

The [writing collection](skills/writing/README.md) develops ideas, interviews the author, drafts across several document types, challenges weak reasoning, edits prose, preserves voice and learns from explicit feedback.

```text
skills/
`-- writing/
    |-- setup-writing/
    |-- writing-write/
    |-- writing-itch/
    |-- writing-interview/
    |-- writing-impact/
    |-- writing-bullshit/
    |-- writing-elements/
    |-- writing-voice/
    `-- writing-learn/
```

The workflows are generic. `setup-writing` carries the initial Andrew McCall profile as an optional asset; it installs that profile separately into `.writing/`. This keeps personal taste out of reusable skill logic.

### Engineering

[Auto Drew](skills/engineering/auto-drew/SKILL.md) is the engineering entry point:
the smallest sufficient change, a task TODO whose `## Done` block is written
first, and evidence at the tested head. One-line triggers send it to a specialist
at the moment one is earned, and a short worker contract travels in the first line
of every kickoff to a started agent. It runs on Claude Code, Codex and Copilot CLI.

Install `auto-drew`, `auto-drew-setup` and `agent-eval` with the skills CLI,
then invoke `auto-drew-setup` by name. Setup asks whether to install locally for the
project or globally for all projects. Its bundled shell script installs the Matt
Pocock, pstack and Diagram Design skills Auto Drew routes to, plus what those
declare they need, each at the commit reviewed in a committed lock, and registers
an `auto-drew-worker` agent on each host. The script's `update` command shows what
changed upstream since the lock and moves it only with `--accept`. The skills CLI,
pinned to one version, owns installation and metadata; upstream files stay unchanged.

Use [Agent Eval](skills/engineering/agent-eval/SKILL.md) (`$agent-eval`) to review
sessions, run its bundled scripts and follow its own improvement method when the
evidence earns a change. It is generic: it evaluates any agent's saved sessions and installs on its own
with `--skill agent-eval`. A bundle or project adds its specifics through a
[profile](skills/engineering/agent-eval/references/profiles.md); Auto Drew's is
`skills/engineering/auto-drew/eval/`.

Use [QA Lead](skills/engineering/qa/SKILL.md) to select about five relevant personas
and run them through your app or tool. Supply a goal or prompt to focus their
journeys, or let the lead choose from the product's promises. It consolidates bugs,
friction and unmet claims into prioritized findings with evidence.
Install `qa` separately with the skills CLI or use the
engineering marketplace plugin; see [QA usage](docs/engineering.md#qa).

See [engineering installation](docs/engineering.md) and the
[first-class eval framework](evals/engineering/README.md). Auto Drew's JSON
scenario corpus includes positive, negative, boundary and composition cases and
stays in the repository, out of every installed skill; the
scorer emits Markdown metrics and accepts judged session observations or blind
harness adapters. [Review real sessions](skills/engineering/agent-eval/references/session-review.md) using
saved public activity, retained TODO state and verified outcomes, then test a
change the [improvement method](skills/engineering/agent-eval/references/improvement.md)
proposes.

## Adding another collection

Add skills under `skills/<collection>/<skill-name>/SKILL.md`. The installer discovers category layouts such as `skills/writing/writing-write/SKILL.md`, so another family can sit alongside writing without changing the installation command.

Keep each skill focused on one job. Use a setup skill only when a collection needs project configuration or shared assets that should not be duplicated across every installed skill.

## Repository layout

```text
skills/
|-- README.md
|-- .agents/plugins/marketplace.json
|-- .claude-plugin/marketplace.json
|-- skills/
|   `-- writing/
|       |-- README.md
|       |-- setup-writing/
|       `-- writing-*/
|-- docs/
|   |-- installation.md
|   `-- PROFILE.md
|-- plugins/
|   `-- writing/
|       |-- plugin.json
|       |-- .codex-plugin/plugin.json
|       |-- .claude-plugin/plugin.json
|       `-- skills/
`-- examples/
    `-- writing/
```

## Writing safety and authorship

- Writing skills do not publish, send or distribute work unless explicitly asked.
- `writing-learn` proposes profile changes and waits for approval before editing.
- Interviews preserve exact phrases separately from paraphrases.
- Reviews distinguish facts, opinion, anecdote and claims needing verification.
