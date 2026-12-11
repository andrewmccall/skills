# Repository guidance

## Agent compatibility

Andrew uses Claude Code, OpenAI Codex and GitHub Copilot. Skills and supporting
workflows should be agent agnostic. Keep essential instructions in portable
`SKILL.md` files and shared resources rather than relying on one host's tools,
paths or metadata. Host-specific UI metadata may supplement the shared workflow.

When a feature requires host-specific configuration, include the required setup
for all three hosts and document how each uses the shared skill. Keep shared
instructions canonical rather than maintaining separate copies per host. Discover
the current host's available capabilities instead of assuming another host's tool
names or configuration. Document any unsupported capability explicitly.

Verify new host-specific instructions against current official documentation and
separate documented compatibility from execution evidence. Skills CLI examples
for this user's full selection use `--agent claude-code codex github-copilot`.

## Writing skills

`skills/writing/` is the only authored source for the writing collection. Keep its
skill instructions, profiles, examples and agent metadata there.

`plugins/writing/skills/` is a generated marketplace package. Do not edit files in
that directory by hand. Regenerate it with:

```sh
bash scripts/package-writing-plugin.sh
```

The `Package writing marketplace plugin` GitHub Actions workflow runs the same
script after changes to the canonical collection and commits the resulting package
to `main`. This keeps the GitHub-importable plugin self-contained without creating
a second maintained source.

Before changing marketplace packaging, validate it with:

```sh
python3 /Users/andrewmccall/.codex/skills/.system/plugin-creator/scripts/validate_plugin.py plugins/writing
```

Also retain the `skills/writing/<skill>/SKILL.md` layout: it is the catalogue used
by `npx skills`.

## Engineering skills

`skills/engineering/` is the only authored engineering source.
`plugins/engineering/skills/` is generated; regenerate with
`bash scripts/package-engineering-plugin.sh`, then run
`python3 scripts/validate-engineering.py`. Keep upstream capabilities unchanged; setup installs, through a pinned skills CLI,
the routed upstream skills and their declared needs at the commits recorded in
`skills/engineering/auto-drew-setup/upstreams.lock.json`. Move that lock only with
`setup.sh update`, reviewing its diff, then `update --accept`, or by merging the weekly
Upstream watch PR (`.github/workflows/upstream-watch.yml`), which does the same. This
repository's own skills are installed unpinned and track `main`; install lines pin only
the CLI, to `CLI_VERSION` in `setup.py`.
`agent-eval` owns the runtime eval scripts and reference guides. It is generic: keep
bundle and project names out of it. A bundle adds its specifics through a profile,
`<skill>/eval/profile.json`; Auto Drew's catalogue, store and review guide are in
`skills/engineering/auto-drew/eval/`. `evals/engineering/` contains repository tests,
development dependencies and, in `suites/`, Auto Drew's frozen suites and `agent-eval`'s
prospective suite. No installed
skill may carry a suite: an agent under test can read every installed file.
`agent-eval`'s improvement method is its own (`references/improvement.md`): do not route
it to the upstream `retro` or `reflect` skills.

Run `python3 -m unittest discover -s evals/engineering/tests -v` and the documented
contract eval (`evals/engineering/README.md`) before finishing changes. Synthetic fixture success validates the
scorer, not actual agent routing. Changes to routing need new boundary cases and
recorded agent observations before claiming measured improvement.
