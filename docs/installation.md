# Installation

This repository follows the installation model provided by the open [`skills` CLI](https://github.com/vercel-labs/skills). The CLI discovers the nested `skills/writing/<skill>/SKILL.md` layout and installs each selected skill into the correct location for the chosen agent.

## Project installation

Run from the project that should receive the skills:

```sh
npx skills@1.10.1 add andrewmccall/skills
```

Project scope is the default. Choose the writing skills you want and the target agents in the interactive installer. Include `setup-writing`, then invoke it once inside the project to create `.writing/` from the bundled profile.

To install only the writing front door and its most common review passes into Codex:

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

Install `writing-itch` and `writing-interview` for idea development, and `writing-learn` when you want approved editing preferences to accumulate in the profile.

## Global installation

```sh
npx skills@1.10.1 add andrewmccall/skills --global
```

The CLI chooses the appropriate global directory for each selected agent. You can constrain installation with `--agent codex`, `--agent claude-code` or another supported agent identifier, or name several: `--agent codex claude-code`.

Each agent reads only its own directories. Codex reads `~/.agents/skills/`; Claude Code reads `~/.claude/skills/` and the project's `.claude/skills/`. To add Claude Code to skills already installed for Codex, rerun `add` with `--agent claude-code`. The CLI links the existing copy instead of duplicating it. `npx skills@1.10.1 list --global --json` shows which agents receive each skill.

A globally installed skill can still use a project-local `.writing/` profile. The project profile wins, which lets one installation serve several repositories with different writing conventions.

## Local checkout

Before the repository is published, or while developing changes:

```sh
npx skills@1.10.1 add /absolute/path/to/skills
```

The installer recommends symlinks for a single source of truth. Use its `--copy` option when the target environment cannot follow links or you want an independent editable copy.

## Useful commands

```sh
npx skills@1.10.1 list
npx skills@1.10.1 remove writing-impact
```

`skills@1.10.1` pins the CLI to `CLI_VERSION` in `skills/engineering/auto-drew-setup/scripts/setup.py`; bump both
together. The skills themselves are unpinned: `andrewmccall/skills` tracks `main`, with no release tags. To update,
rerun the `add` command you installed with (and, for the engineering collection, `auto-drew-setup` after it).

Use `npx skills@1.10.1 add andrewmccall/skills --list` to inspect the repository catalog without installing anything.

## Other compatible tools

The source format is still ordinary `SKILL.md`. If a host is not supported by the CLI, copy an individual directory under `skills/writing/` into the host's skill discovery directory. Run `setup-writing` or copy its bundled profile asset to `.writing/` separately.

## Claude Code plugin marketplace

The repository is also a Claude Code marketplace, defined in `.claude-plugin/marketplace.json`:

```text
/plugin marketplace add andrewmccall/skills
/plugin install writing@andrewmccall-skills
/plugin install engineering@andrewmccall-skills
```

Plugin skills are namespaced, for example `/engineering:auto-drew`. The plugins ship the same generated packages as the ChatGPT marketplace. Use either the plugin or `npx skills` for a given skill, not both, or Claude Code will list it twice.

## ChatGPT plugin marketplace

For a ChatGPT workspace, an owner or administrator can import this GitHub repository
as a plugin marketplace from **Workspace settings → Plugins → Add → Import
marketplace**. Use `https://github.com/andrewmccall/skills` as the source, leave
the import path blank, and choose the branch or revision to track. The repository
manifest is `.agents/plugins/marketplace.json` and publishes the `writing` plugin.

The CLI catalogue remains canonical at `skills/writing/`. The marketplace plugin
contains a generated package at `plugins/writing/skills/`, because GitHub
marketplace imports must be able to read every skill within the plugin package
itself. Do not edit that package: GitHub Actions regenerates it whenever the
canonical collection changes. GitHub marketplace sync is separate from the CLI:
marketplace imports sync from GitHub on their own schedule, while CLI
installations are updated explicitly in each destination by rerunning `add`. Availability still depends
on the ChatGPT plan, workspace controls, role and product surface.

## Engineering collection

Install `auto-drew`, `auto-drew-setup` and `auto-drew-eval` (unpinned, tracking `main`), then run setup in the
target project to install the routed third-party specialists at their locked commits. Update by rerunning both. See [Auto Drew installation](engineering.md)
for the upstream lock, reviewing updates, conflict preservation and validation.
