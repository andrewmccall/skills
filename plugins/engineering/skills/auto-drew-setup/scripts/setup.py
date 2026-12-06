#!/usr/bin/env python3
"""Discover the current Auto Drew bundle, then let the skills CLI install it."""
import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path


ENTRY = ('auto-drew', 'auto-drew-setup', 'auto-drew-eval')
MATT = ('grilling', 'domain-modeling', 'codebase-design', 'tdd', 'retro', 'writing-for-agents')
PSTACK = ('how', 'why', 'architect', 'arena', 'interrogate', 'reflect', 'blast-radius', 'correct',
          'benchmark-checklist',
          'show-me-your-work', 'create-verification-skill', 'maintain-verification-skill',
          'create-formal-verification-skill', 'maintain-formal-verification-skill')
DIAGRAM = ('diagram-design',)
EXCLUDED = {'poteto-mode', 'setup-pstack', 'setup-matt-pocock-skills', 'figure-it-out', 'orchestrate'}
CLI = ('npx', '--yes', 'skills@latest')


def source_tree(source, destination):
    local = Path(source).expanduser()
    if local.is_dir():
        return local.resolve()
    if re.fullmatch(r'[\w.-]+/[\w.-]+', source):
        url = f'https://github.com/{source}.git'
    elif source.startswith('https://'):
        url = source
    else:
        raise ValueError(f'Expected a repository slug, HTTPS Git URL or local directory: {source}')
    subprocess.run(['git', 'clone', '--depth', '1', '--quiet', '--', url, str(destination)], check=True)
    return destination


def inventory(root):
    search = root / 'skills' if (root / 'skills').is_dir() else root
    found = {}
    for leaf in sorted(search.rglob('SKILL.md')):
        text = leaf.read_text()
        frontmatter = re.match(r'\A---\n(.*?)\n---(?:\n|\Z)', text, re.S)
        if not frontmatter:
            continue
        name = re.search(r'^name:\s*[\'"]?([a-z0-9-]+)[\'"]?\s*$', frontmatter[1], re.M)
        if not name:
            continue
        name = name[1]
        if name in found:
            raise ValueError(f'Ambiguous upstream skill {name}: {found[name]} and {leaf.parent}')
        found[name] = leaf.parent
    return found


def dependencies(folder, known):
    text = '\n'.join(path.read_text() for path in sorted(folder.rglob('*.md')))
    tokens = set(re.findall(r'[a-z][a-z0-9]*(?:-[a-z0-9]+)+', text))
    tokens.update(re.findall(r'(?:[`"*]|/)([a-z][a-z0-9-]*)(?=[`"*/\s.,!?)]|$)', text))
    selected = tokens & known
    selected.update(name for name in known if name.startswith('principle-') and name[10:] in tokens)
    missing = {name for name in tokens if name.startswith('principle-')
               and not name.endswith('-') and name not in known}
    if missing:
        raise ValueError(f'{folder.name} references unavailable principles: {", ".join(sorted(missing))}')
    return selected - EXCLUDED


def discover(trees):
    catalogs = [inventory(root) for root in trees]
    principles = {name for name in catalogs[2] if name.startswith('principle-')}
    if not principles:
        raise ValueError('The pstack source has no principle skills')
    selected = {}
    seeds = (ENTRY, MATT, (*PSTACK, *sorted(principles)), DIAGRAM)
    for owner, names in enumerate(seeds):
        for name in names:
            if name not in catalogs[owner]:
                raise ValueError(f'Required skill {name} is absent from source {owner + 1}')
            selected[name] = owner
    known = set().union(*(catalog.keys() for catalog in catalogs))
    pending = list(selected)
    while pending:
        name = pending.pop()
        owner = selected[name]
        for dependency in dependencies(catalogs[owner][name], known):
            if dependency in selected:
                continue
            choices = [i for i, catalog in enumerate(catalogs) if dependency in catalog]
            dependency_owner = owner if owner in choices else choices[0]
            selected[dependency] = dependency_owner
            pending.append(dependency)
    return [sorted(name for name, owner in selected.items() if owner == i) for i in range(len(catalogs))]


def choose_scope(args):
    if args.global_scope:
        return True, Path.cwd()
    if args.project is not None:
        project = Path(args.project).expanduser().resolve()
        if not project.is_dir():
            raise ValueError(f'Project directory does not exist: {project}')
        return False, project
    if not sys.stdin.isatty():
        raise ValueError('Choose local or global setup: pass --project PATH or --global')
    print(f'Setup scope: 1) Local project, {Path.cwd()}  2) Global, all projects')
    choice = input('Choose 1 or 2 [1]: ').strip()
    if choice in {'', '1', 'local', 'project'}:
        return False, Path.cwd()
    if choice in {'2', 'global'}:
        return True, Path.cwd()
    raise ValueError('Expected local/1 or global/2')


HOSTS = {'claude': 'claude-code', 'codex': 'codex', 'copilot': 'github-copilot'}
HOST_ENV = {'CODEX_THREAD_ID': 'codex', 'COPILOT_CLI': 'github-copilot', 'CLAUDECODE': 'claude-code'}


def ancestry(pid=None):
    """Command basenames of this process's ancestors, nearest first."""
    names, pid = [], pid or os.getppid()
    for _ in range(32):
        try:
            out = subprocess.run(['ps', '-o', 'ppid=,comm=', '-p', str(pid)],
                                 capture_output=True, text=True, check=True).stdout.split(None, 1)
        except (OSError, subprocess.CalledProcessError):
            break
        if len(out) < 2:
            break
        names.append(Path(out[1].strip()).name)
        pid = int(out[0])
        if pid <= 1:
            break
    return names


def host_agent(env=None, chain=None):
    """The host this runs in: the nearest host process wins, because a CLI started
    from another inherits its parent's marker variables (CLAUDECODE survives into Codex)."""
    env = os.environ if env is None else env
    for name in ancestry() if chain is None else chain:
        if name in HOSTS:
            return HOSTS[name]
    found = {agent for key, agent in HOST_ENV.items() if env.get(key)}
    if len(found) == 1:
        return found.pop()
    raise ValueError('Cannot tell which host this runs in; pass --agent claude-code, codex or github-copilot')


ROUTE = re.compile(r'\.\./([a-z0-9][a-z0-9-]*)/SKILL\.md')
MARK = 'Generated by auto-drew-setup; rerun setup to refresh.'
DESCRIPTION = ('Engineering worker started by an Auto Drew parent. Use for delegated implementation, '
               'debugging, investigation or review whose kickoff names a task TODO.')


def explicit_only(skill):
    text = (skill / 'SKILL.md').read_text()
    match = re.match(r'\A---\n(.*?)\n---(?:\n|\Z)', text, re.S)
    marked = bool(match and re.search(r'^disable-model-invocation:\s*true\s*$', match[1], re.M))
    policy = skill / 'agents/openai.yaml'
    yaml_marked = policy.is_file() and re.search(r'allow_implicit_invocation:\s*false', policy.read_text())
    return marked, bool(yaml_marked)


def verify(cwd, agent, global_scope, names):
    command = [*CLI, 'list', '--agent', agent, '--json']
    if global_scope:
        command.append('--global')
    result = subprocess.run(command, cwd=cwd, check=True, capture_output=True, text=True)
    rows = json.loads(result.stdout)
    installed = {row['name']: Path(row['path']) for row in rows}
    missing = names - installed.keys()
    if missing:
        raise ValueError(f'CLI did not report installed skills: {", ".join(sorted(missing))}')
    for name in names:
        leaf = installed[name] / 'SKILL.md'
        if not leaf.is_file() or not leaf.read_text().strip():
            raise ValueError(f'Installed skill is unreadable: {leaf}')
    # Routed skills are read by path; check them as the router sees them, symlinked or not.
    routes = set()
    for router in ('auto-drew', 'auto-drew-eval'):
        base = installed[router]
        found = set(ROUTE.findall(''.join(p.read_text() for p in sorted(base.rglob('*.md')))))
        unreachable = sorted(r for r in found if not (base / '..' / r / 'SKILL.md').is_file()
                             or not Path(os.path.normpath(base / '..' / r / 'SKILL.md')).is_file())
        if unreachable:
            raise ValueError(f'{agent}: not readable at ../<name>/SKILL.md from {base}: {", ".join(unreachable)}')
        routes |= found
    # Codex reads only agents/openai.yaml; Claude Code and Copilot only the SKILL.md mark.
    marks = {name: explicit_only(installed[name]) for name in names}
    unmarked = sorted(name for name, (frontmatter, policy) in marks.items()
                      if (frontmatter and not policy if agent == 'codex' else policy and not frontmatter))
    if unmarked:
        print(f'Note: {agent} will offer {len(unmarked)} explicit-only skills implicitly because '
              f'their upstream lacks the {agent} mark: {", ".join(unmarked)}')
    print(f'Verified {len(names)} installed skills and {len(routes)} routes for {agent}.')
    return installed['auto-drew']


def worker_agent(agent, global_scope, cwd, entry):
    """Register a worker agent where the host has custom agents. Returns its path or None."""
    home = Path.home()
    if agent == 'claude-code':
        folder, name = (home / '.claude' if global_scope else cwd / '.claude') / 'agents', 'auto-drew-worker.md'
    elif agent == 'github-copilot':
        base = Path(os.environ.get('COPILOT_HOME', home / '.copilot')) if global_scope else cwd / '.github'
        folder, name = base / 'agents', 'auto-drew-worker.agent.md'
    elif agent == 'codex':
        base = Path(os.environ.get('CODEX_HOME', home / '.codex')) if global_scope else cwd / '.codex'
        folder, name = base / 'agents', 'auto-drew-worker.toml'
    else:
        print(f'No worker agent definition for {agent}; the kickoff line in auto-drew still applies.')
        return None
    contract = f'Read {entry}/references/worker.md before anything else.'
    if agent == 'codex':
        text = (f'# {MARK}\nname = "auto-drew-worker"\ndescription = {json.dumps(DESCRIPTION)}\n'
                f'developer_instructions = {json.dumps(contract + f" Then read {entry}/SKILL.md in full.")}\n')
    else:
        text = (f'---\nname: auto-drew-worker\ndescription: {json.dumps(DESCRIPTION)}\nskills:\n  - auto-drew\n---\n'
                f'<!-- {MARK} -->\n{contract} The auto-drew skill is preloaded; its folder is {entry}.\n')
    path = folder / name
    if path.exists() and MARK not in path.read_text():
        print(f'Left alone, not written by setup: {path}')
        return None
    folder.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    print(f'Worker agent for {agent}: {path}')
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', nargs='?', choices=['install', 'update'], default='install',
                        help='Both refresh this bundle through targeted skills add commands')
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument('--project', nargs='?', const='.', metavar='PATH', help='Local project, default current directory')
    scope.add_argument('--global', dest='global_scope', action='store_true', help='Global installation')
    parser.add_argument('--agent', dest='agents', action='append', metavar='AGENT',
                        help='Target skills CLI agent (claude-code, codex, github-copilot); repeat for several. '
                             'Default: the running host, else an error')
    parser.add_argument('--source', default='andrewmccall/skills', help='Authored bundle source, or a persistent local checkout')
    parser.add_argument('--matt-source', default='mattpocock/skills', help='Override Matt source for local development')
    parser.add_argument('--pstack-source', default='backnotprop/pstack', help='Override pstack source for local development')
    parser.add_argument('--diagram-source', default='cathrynlavery/diagram-design', help='Override diagram source for local development')
    parser.add_argument('--dry-run', action='store_true', help='Discover current dependencies and print commands without installing')
    args = parser.parse_args(argv)
    agents = args.agents or [host_agent()]
    global_scope, cwd = choose_scope(args)
    sources = [str(Path(source).expanduser().resolve()) if Path(source).expanduser().is_dir() else source
               for source in [args.source, args.matt_source, args.pstack_source, args.diagram_source]]
    with tempfile.TemporaryDirectory(prefix='auto-drew-setup-') as temporary:
        trees = [source_tree(source, Path(temporary) / str(i)) for i, source in enumerate(sources)]
        groups = discover(trees)
        names = set().union(*map(set, groups))
        print(f'Auto Drew {args.action}: {"global" if global_scope else "local"} for {", ".join(agents)}, {cwd}')
        print(f'Discovered {sum(name.startswith("principle-") for name in names)} principles; {len(names)} skills total.')
        for source, skills in zip(sources, groups):
            command = [*CLI, 'add', source, '--agent', *agents, '--skill', *skills, '--yes']
            if global_scope:
                command.append('--global')
            print(shlex.join(command), flush=True)
            if not args.dry_run:
                subprocess.run(command, cwd=cwd, check=True)
        if not args.dry_run:
            for agent in agents:
                worker_agent(agent, global_scope, cwd, verify(cwd, agent, global_scope, names))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
