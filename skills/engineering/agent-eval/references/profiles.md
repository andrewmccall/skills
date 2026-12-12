# Profiles: adding specifics

`agent-eval` knows a method, not a bundle. A profile is the one place where a
skill bundle or a project adds what the method needs to know about it. Nothing
else in this skill should name a bundle; if a review needs a bundle-specific rule,
it belongs in that bundle's profile.

## The four hooks

A profile is a JSON file. Every hook is optional, and every path is relative to
the profile's own directory (`store` may also start with `~`).

```json
{
  "schema_version": 1,
  "name": "my-bundle",
  "description": "What this profile is for.",
  "catalogue": "catalogue.json",
  "store": "~/.agent/my-bundle",
  "suite": "suite.json",
  "guide": "guide.md"
}
```

| Hook | Supplies | Without it |
|---|---|---|
| `catalogue` | The capabilities an agent can invoke, each with a relative `cost` and the nested `children` it supports. Enables routing, precision/recall and ceremony metrics. | Any capability name is accepted and counted; routing metrics are N/A; a case may not declare `expected` routes. |
| `store` | Where review artifacts go, so reviews sit beside the bundle's own task state. | `~/.agent/agent-eval`. |
| `suite` | The default suite for `--suite`. | `--suite` is required. |
| `guide` | A Markdown guide the reviewing agent reads first: where the bundle keeps task state, how to find its sessions, what its routes mean, its improvement rules. | The reviewer works from the generic guides. |

Unknown keys are refused, so a misspelt hook fails instead of being ignored.
Command-line flags win over the profile: `--suite`, `--catalogue`, `--store`.

A catalogue has this shape. `support_only` marks a capability that is only ever
nested support and needs a parent invocation:

```json
{
  "schema_version": 1,
  "skills": {
    "tdd": {"cost": 2, "children": ["codebase-design"]},
    "codebase-design": {"cost": 2, "children": []},
    "writing-for-agents": {"cost": 1, "children": [], "support_only": true}
  }
}
```

Costs are rough relative weights for comparing ceremony, not tokens or money.

## Where a profile lives

- **In a bundle:** `eval/profile.json` inside one of the bundle's installed
  skills. It is found as a sibling of this skill, `../<skill>/eval/profile.json`,
  and named by that skill's directory: `--profile <skill>`.
- **In a project:** `.agent-eval/profile.json` at the project root, for specifics
  that belong to one codebase. It is found from the working directory.
- **Anywhere:** `--profile /path/to/profile.json`, or a directory holding one.

With no `--profile`, the scripts use the project's profile if there is one, else
the only installed one, and stop when several are installed and none is chosen.
`--profile none` selects no profile. `evaluate.py profiles` lists what is in view.
Every report names the profile that supplied its specifics.

## What a profile must not carry

A profile that ships inside an installed skill is readable by every agent that
has the skill, including one under test. So:

- **No rubric in an installed profile.** A suite with expected routes or outcome
  criteria belongs in a repository or the artifact store, not in a skill. Leave
  `suite` out of an installed profile unless the suite holds nothing an agent
  could use to pass. A catalogue is safe: it lists costs, not answers.
- **No secrets and no session data.**
- **No instructions that change how work is done.** The guide informs a review.
  The bundle's operating instructions stay in the bundle's own skills.

## Adding a bundle

1. Write the catalogue from the bundle's real routes. Give each capability a
   cost and list only the nested calls it actually makes.
2. Write the guide: evidence the bundle leaves, how its task state maps to
   `--history` or `--session`, and anything a reviewer would otherwise get wrong.
3. Add `eval/profile.json` to the bundle's entry skill and check it:

   ```sh
   python3 /installed/agent-eval/scripts/evaluate.py profiles
   python3 /installed/agent-eval/scripts/evaluate.py --profile my-bundle \
     --suite /path/to/a/suite.json validate
   ```

4. Keep the bundle's frozen suites where agents under test cannot read them, and
   pass them with `--suite`.

## Not hooks

Profiles hold data and guidance. They cannot run commands, add extractors or
change scoring: a new session format or metric is a change to this skill's
scripts. Host differences (Claude Code, Codex, Copilot CLI) are handled by the
session formats and the reference adapter, not by profiles.
