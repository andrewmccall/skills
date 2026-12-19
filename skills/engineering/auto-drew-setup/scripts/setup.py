#!/usr/bin/env python3
"""Install Auto Drew's routed upstream skills from a reviewed lock, or review upstream changes to it."""
import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path


CLI_VERSION = '1.10.1'  # The one place to bump the skills CLI; review its changelog first.
CLI = ('npx', '--yes', f'skills@{CLI_VERSION}')
HERE = Path(__file__).resolve().parents[1]
LOCK = HERE / 'upstreams.lock.json'
ENTRY = ('auto-drew', 'auto-drew-setup', 'agent-eval')
ROUTERS = ('auto-drew', 'agent-eval')
ENTRY_SOURCE = 'andrewmccall/skills'
RETIRED = {'auto-drew-eval': 'agent-eval'}  # Entry skills renamed; an old copy lingers until removed.
# Competing top-level modes and their installers; never installed even when named.
EXCLUDED = {'poteto-mode', 'setup-pstack', 'setup-matt-pocock-skills', 'figure-it-out', 'orchestrate'}
ROUTE = re.compile(r'\.\./([a-z0-9][a-z0-9-]*)/SKILL\.md')
# What a skill declares it needs: a ../name/SKILL.md link, a `name` or `/name` in backticks,
# **name** (or "name") followed by "skill" or "principle skill", or 'Skill tool with "name"'.
TICKED = re.compile(r'`/?([a-z][a-z0-9-]*)`')
NAMED = re.compile(r'(?:\*\*|")/?([a-z][a-z0-9-]*)(?:\*\*|")\s+(principle\s+)?skill\b', re.I)
TOOL = re.compile(r'[Ss]kill tool with "/?([a-z][a-z0-9-]*)"')


def inventory(root):
    search = root / 'skills' if (root / 'skills').is_dir() else root
    found = {}
    for leaf in sorted(search.rglob('SKILL.md')):
        frontmatter = re.match(r'\A---\n(.*?)\n---(?:\n|\Z)', leaf.read_text(), re.S)
        name = frontmatter and re.search(r'^name:\s*[\'"]?([a-z0-9-]+)[\'"]?\s*$', frontmatter[1], re.M)
        if not name:
            continue
        if name[1] in found:
            raise ValueError(f'Ambiguous upstream skill {name[1]}: {found[name[1]]} and {leaf.parent}')
        found[name[1]] = leaf.parent
    return found


def routes(args):
    """Skills the routers read by path: the seeds of the selection. The routers are this
    setup's siblings, or those in --source when developing the authored bundle."""
    catalog = inventory(Path(args.source).expanduser().resolve()) if args.source else {}
    found = set()
    for router in ROUTERS:
        folder = catalog.get(router, HERE.parent / router)
        if not (folder / 'SKILL.md').is_file():
            raise ValueError(f'Router {router} is missing: {folder}')
        found |= set(ROUTE.findall(''.join(p.read_text() for p in sorted(folder.rglob('*.md')))))
    return found - set(ENTRY)


def needs(folder, known):
    text = '\n'.join(path.read_text() for path in sorted(folder.rglob('*.md')))
    names = set(ROUTE.findall(text)) | set(TICKED.findall(text)) | set(TOOL.findall(text))
    for name, principle in NAMED.findall(text):
        if principle and not name.startswith('principle-'):
            name = f'principle-{name}'
            if name not in known:
                raise ValueError(f'{folder.name} references an unavailable principle: {name}')
        names.add(name)
    return (names & known) - EXCLUDED - set(ENTRY)


def select(seeds, catalogs, previous):
    """Routed skills plus what they declare they need, each from one source.
    A skill keeps its locked source; otherwise the referrer's source, then lock order, wins."""
    known = set().union(*catalogs.values())

    def owner(name, near=None):
        if previous.get(name) in catalogs and name in catalogs[previous[name]]:
            return previous[name]
        if near and name in catalogs[near]:
            return near
        return next((source for source, catalog in catalogs.items() if name in catalog), None)

    chosen, why, pending = {}, {}, []
    for name in sorted(seeds):
        source = owner(name)
        if source is None:
            raise ValueError(f'Routed skill {name} is in no upstream source')
        chosen[name], why[name] = source, 'routed'
        pending.append(name)
    while pending:
        name = pending.pop()
        for need in sorted(needs(catalogs[chosen[name]][name], known)):
            if need not in chosen:
                chosen[need], why[need] = owner(need, chosen[name]), f'needed by {name}'
                pending.append(need)
    return chosen, why


def content_hash(folder):
    """The skills CLI's computedHash of an installed skill folder (skills README, "Lock File Content Hash")."""
    folder = Path(folder).resolve()
    files = []
    for directory, subdirectories, names in os.walk(folder, followlinks=True):
        subdirectories[:] = [d for d in subdirectories if d not in {'.git', '__pycache__', '__pypackages__'}]
        for name in names:
            path = Path(directory) / name
            if name == 'metadata.json' or not path.is_file():
                continue
            data = path.read_bytes()
            if b'\0' not in data:
                data = data.replace(b'\r\n', b'\n')
            files.append((path.relative_to(folder).as_posix().encode(), data))
    digest = hashlib.sha256()
    for relative, data in sorted(files):
        digest.update(relative + b'\0' + str(len(data)).encode() + b'\0' + data)
    return digest.hexdigest()


def git(*args, cwd=None):
    return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def clone(source, destination, commit=None):
    """Clone a source at its HEAD, or at the given commit."""
    if re.fullmatch(r'[\w.-]+/[\w.-]+', source):
        url = f'https://github.com/{source}.git'
    elif source.startswith('https://') or Path(source).is_absolute():
        url = source
    else:
        raise ValueError(f'Expected a repository slug, HTTPS Git URL or absolute path: {source}')
    lazy = ['--filter=blob:none'] if '://' in url else []
    subprocess.run(['git', 'clone', '--quiet', *lazy, '--', url, str(destination)], check=True)
    if commit:
        subprocess.run(['git', '-c', 'advice.detachedHead=false', 'checkout', '--quiet', commit], cwd=destination, check=True)
    return destination


def read_lock(path):
    lock = json.loads(Path(path).read_text())
    if not isinstance(lock.get('sources'), dict):
        raise ValueError(f'{path} has no "sources"')
    return lock


def listing(lines, everything, limit=20):
    shown = lines if everything else lines[:limit]
    print(''.join(f'    {line.strip()}\n' for line in shown), end='')
    if len(lines) > len(shown):
        print(f'    ... and {len(lines) - len(shown)} more (--patch lists them all)')


def survey(lock, args, workdir):
    """Clone each locked source at HEAD into workdir and reselect. Returns one report per source and what blocks
    accepting them: upstream principles the auto-drew index does not route, and routed skills no source ships.
    With args.pinned each source stays at its locked commit, so only the selection can change."""
    pinned = getattr(args, 'pinned', False)
    previous = {name: source for source, entry in lock['sources'].items() for name in entry.get('skills', {})}
    reports = {}
    for i, (source, entry) in enumerate(lock['sources'].items()):
        tree = clone(source, Path(workdir) / str(i), entry.get('commit') if pinned else None)
        reports[source] = {'tree': tree, 'old': entry.get('commit'), 'head': git('rev-parse', 'HEAD', cwd=tree).strip(),
                           'catalog': inventory(tree), 'before': entry.get('skills', {})}
    catalogs = {source: report['catalog'] for source, report in reports.items()}
    known = set().union(*catalogs.values())
    seeds = routes(args)
    blocked = {'unindexed': sorted({n for n in known if n.startswith('principle-')} - seeds),
               'missing': sorted(seeds - known)}
    chosen, why = select(seeds & known, catalogs, previous)
    for source, report in reports.items():
        tree, before, skills = report['tree'], report['before'], {}
        for name in sorted(n for n, s in chosen.items() if s == source):
            path = catalogs[source][name].relative_to(tree).as_posix()
            skills[name] = {'path': path, 'skillFolderHash': git('rev-parse', f'HEAD:{path}', cwd=tree).strip(),
                            'computedHash': content_hash(catalogs[source][name])}
        report.update(skills=skills, why={name: why[name] for name in skills},
                      changed=sorted(n for n in skills.keys() & before.keys()
                                     if skills[n]['computedHash'] != before[n].get('computedHash')),
                      added=sorted(skills.keys() - before.keys()), removed=sorted(before.keys() - skills.keys()))
        report['moved'] = bool(report['changed'] or report['added'] or report['removed']) or report['old'] != report['head']
    return reports, blocked


def accepted(lock, reports):
    """The lock with each source moved to its surveyed HEAD and selection."""
    rest = {key: value for key, value in lock.items() if key not in ('sources', 'blocked')}
    return {**rest, 'sources': {source: {'commit': r['head'], 'skills': r['skills']} for source, r in reports.items()}}


def review(args):
    """Fetch each upstream's HEAD, print what changed in the selected skills, and move the lock only with --accept."""
    lock = read_lock(args.lock)
    with tempfile.TemporaryDirectory(prefix='auto-drew-review-') as temporary:
        reports, blocked = survey(lock, args, temporary)
        problems = ([f'Upstream principles missing from auto-drew\'s ## Principles index: {", ".join(blocked["unindexed"])}. '
                     'Add a line for each.'] if blocked['unindexed'] else []) + \
                   ([f'Routed skills in no upstream source: {", ".join(blocked["missing"])}. '
                     'Change or remove their routes.'] if blocked['missing'] else [])
        if problems:
            raise ValueError(' '.join(problems) + ' Then rerun update.')
        for source, report in reports.items():
            tree, head, old, before, skills = (report[k] for k in ('tree', 'head', 'old', 'before', 'skills'))
            changed, added, removed = report['changed'], report['added'], report['removed']
            same = len(skills) - len(changed) - len(added)
            print(f'{source}: {(old or "unlocked")[:12]} -> {head[:12]}'
                  + ('' if changed or added or removed else ' (selected skills unchanged)'))
            for name in changed:
                paths = sorted({before[name]['path'], skills[name]['path']})
                stat = git('diff', '--stat=100', old, head, '--', *paths, cwd=tree)
                print(f'  ~ {name}: {stat.strip().splitlines()[-1].strip() if stat.strip() else "moved"}')
                listing(stat.splitlines()[:-1], args.patch)
                if args.patch:
                    print(git('diff', old, head, '--', *paths, cwd=tree))
            for name in added:
                files = git('ls-tree', '-r', '--name-only', head, '--', skills[name]['path'], cwd=tree).split()
                print(f'  + {name} ({report["why"][name]}): {len(files)} files')
                listing(files, args.patch)
            for name in removed:
                print(f'  - {name}: no longer routed or needed')
            if same and (changed or added or removed):
                print(f'  = {same} unchanged')
    if not any(report['moved'] for report in reports.values()) and 'blocked' not in lock:
        print('Lock is current; nothing to accept.')
    elif args.accept:
        Path(args.lock).write_text(json.dumps(accepted(lock, reports), indent=2) + '\n')
        print(f'Lock moved: {args.lock}. Run install to apply it.')
    else:
        print('Lock unchanged and nothing installed. After review, rerun update with --accept to move the lock.')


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


def cli_lock(global_scope, cwd):
    """The skills CLI's own record of what it installed in this scope."""
    if global_scope:
        state = os.environ.get('XDG_STATE_HOME')
        path = Path(state) / 'skills/.skill-lock.json' if state else Path.home() / '.agents/.skill-lock.json'
    else:
        path = cwd / 'skills-lock.json'
    return json.loads(path.read_text()).get('skills', {}) if path.is_file() else {}


def mismatches(lock, installed, recorded):
    """Every way the installed upstream skills differ from the committed lock."""
    found = []
    for source, entry in lock['sources'].items():
        for name, pinned in entry['skills'].items():
            cli = recorded.get(name, {})
            if cli.get('commit') != entry['commit']:
                found.append(f'{name}: the CLI recorded commit {cli.get("commit")}, lock has {entry["commit"]}')
            for key in ('skillFolderHash', 'computedHash'):
                if key in cli and cli[key] != pinned[key]:
                    found.append(f'{name}: the CLI recorded {key} {cli[key]}, lock has {pinned[key]}')
            if name in installed and content_hash(installed[name]) != pinned['computedHash']:
                found.append(f'{name}: installed files differ from the lock ({installed[name]})')
    return found


def verify(cwd, agent, global_scope, lock, recorded):
    command = [*CLI, 'list', '--agent', agent, '--json']
    if global_scope:
        command.append('--global')
    result = subprocess.run(command, cwd=cwd, check=True, capture_output=True, text=True)
    installed = {row['name']: Path(row['path']) for row in json.loads(result.stdout)}
    pinned = {name for entry in lock['sources'].values() for name in entry['skills']}
    absent = sorted(set(ENTRY) - installed.keys())
    if absent:
        add = [*CLI, 'add', ENTRY_SOURCE, '--skill', *ENTRY, '--agent', agent, '--yes']
        raise ValueError(f'{agent}: entry skills not installed: {", ".join(absent)}. Install them first: '
                         + shlex.join(add + (['--global'] if global_scope else [])))
    missing = pinned - installed.keys()
    if missing:
        raise ValueError(f'CLI did not report installed skills: {", ".join(sorted(missing))}')
    wrong = mismatches(lock, installed, recorded)
    if wrong:
        raise ValueError(f'{agent}: installed skills do not match the lock:\n  ' + '\n  '.join(wrong))
    for name in pinned | set(ENTRY):
        leaf = installed[name] / 'SKILL.md'
        if not leaf.is_file() or not leaf.read_text().strip():
            raise ValueError(f'Installed skill is unreadable: {leaf}')
    # Routed skills are read by path; check them as the router sees them, symlinked or not.
    found = set()
    for router in ROUTERS:
        base = installed[router]
        routed = set(ROUTE.findall(''.join(p.read_text() for p in sorted(base.rglob('*.md')))))
        unreachable = sorted(r for r in routed if not (base / '..' / r / 'SKILL.md').is_file()
                             or not Path(os.path.normpath(base / '..' / r / 'SKILL.md')).is_file())
        if unreachable:
            raise ValueError(f'{agent}: not readable at ../<name>/SKILL.md from {base}: {", ".join(unreachable)}')
        found |= routed
    # Codex reads only agents/openai.yaml; Claude Code and Copilot only the SKILL.md mark.
    marks = {name: explicit_only(installed[name]) for name in pinned | set(ENTRY)}
    unmarked = sorted(name for name, (frontmatter, policy) in marks.items()
                      if (frontmatter and not policy if agent == 'codex' else policy and not frontmatter))
    if unmarked:
        print(f'Note: {agent} will offer {len(unmarked)} explicit-only skills implicitly because '
              f'their upstream lacks the {agent} mark: {", ".join(unmarked)}')
    print(f'Verified {len(pinned)} locked skills and {len(found)} routes for {agent}.')
    return installed['auto-drew']


def worker_agent(agent, global_scope, cwd, entry):
    """Register a worker agent where the host has custom agents. Returns its path or None."""
    home = Path.home()
    if agent == 'claude-code':
        folder, name = (home / '.claude' if global_scope else cwd / '.claude') / 'agents', 'auto-drew-worker.md'
    elif agent == 'github-copilot':
        base = Path(os.environ.get('COPILOT_HOME') or home / '.copilot') if global_scope else cwd / '.github'
        folder, name = base / 'agents', 'auto-drew-worker.agent.md'
    elif agent == 'codex':
        base = Path(os.environ.get('CODEX_HOME') or home / '.codex') if global_scope else cwd / '.codex'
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


def install(args):
    agents = args.agents or [host_agent()]
    global_scope, cwd = choose_scope(args)
    lock = read_lock(args.lock)
    if 'blocked' in lock:
        raise ValueError(f'{args.lock} is blocked until auto-drew routes change: {json.dumps(lock["blocked"])}. '
                         'Change the routes, then rerun update --accept.')
    scope = ['--global'] if global_scope else []
    pinned = {name for entry in lock['sources'].values() for name in entry['skills']}
    unlocked = routes(args) - pinned
    if unlocked:
        raise ValueError(f'Routed skills missing from {args.lock}: {", ".join(sorted(unlocked))}. Run update.')
    print(f'Auto Drew install: {"global" if global_scope else "local"} for {", ".join(agents)}, {cwd}')
    print(f'Lock {args.lock}: {len(pinned)} skills from {len(lock["sources"])} sources; skills CLI {CLI_VERSION}.')
    commands = []
    if args.source:
        commands.append([*CLI, 'add', str(Path(args.source).expanduser().resolve()), '--agent', *agents, '--skill', *ENTRY, '--yes', *scope])
    for source, entry in lock['sources'].items():
        if entry['skills']:
            commands.append([*CLI, 'add', f'{source}@{entry["commit"]}', '--agent', *agents,
                             '--skill', *sorted(entry['skills']), '--yes', *scope])
    for command in commands:
        print(shlex.join(command), flush=True)
        if not args.dry_run:
            subprocess.run(command, cwd=cwd, check=True)
    if args.dry_run:
        return
    recorded = cli_lock(global_scope, cwd)
    stale = sorted(name for name, row in recorded.items()
                   if row.get('source') in lock['sources'] and name not in pinned | set(ENTRY))
    for agent in agents:
        worker_agent(agent, global_scope, cwd, verify(cwd, agent, global_scope, lock, recorded))
    for old in sorted(RETIRED.keys() & recorded.keys()):
        print(f'{old} is now {RETIRED[old]}. Remove the old copy: '
              + shlex.join([*CLI, 'remove', '--skill', old, '--agent', *agents, '--yes', *scope]))
    if stale:
        remove = [*CLI, 'remove', '--skill', *stale, '--agent', *agents, '--yes', *scope]
        if args.prune:
            print(shlex.join(remove), flush=True)
            subprocess.run(remove, cwd=cwd, check=True)
        else:
            print(f'Installed from the locked sources but not routed or needed: {", ".join(stale)}. '
                  f'Rerun install with --prune to remove them: {shlex.join(remove)}')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', nargs='?', choices=['install', 'update'], default='install',
                        help='install: the lock into the chosen scope. update: review upstream HEADs against the lock')
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument('--project', nargs='?', const='.', metavar='PATH', help='Local project, default current directory')
    scope.add_argument('--global', dest='global_scope', action='store_true', help='Global installation')
    parser.add_argument('--agent', dest='agents', action='append', metavar='AGENT',
                        help='Target skills CLI agent (claude-code, codex, github-copilot); repeat for several. '
                             'Default: the running host, else an error')
    parser.add_argument('--lock', default=str(LOCK), help='Upstream lock to install from or review (default: bundled)')
    parser.add_argument('--accept', action='store_true', help='update: write the reviewed upstream HEADs into the lock')
    parser.add_argument('--patch', action='store_true', help='update: print the full diff of each changed skill')
    parser.add_argument('--pinned', action='store_true',
                        help='update: reselect at the locked commits, taking no upstream change; '
                             'for dropping or adding a route without reviewing new upstream content')
    parser.add_argument('--prune', action='store_true',
                        help='install: remove skills from the locked sources that the lock no longer selects')
    parser.add_argument('--source', help='Local checkout of the authored bundle: install its entry skills and read its routes')
    parser.add_argument('--dry-run', action='store_true', help='install: print the commands without running them')
    args = parser.parse_args(argv)
    if args.source and not Path(args.source).expanduser().is_dir():
        raise ValueError(f'--source must be a local checkout: {args.source}')
    review(args) if args.action == 'update' else install(args)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
