#!/usr/bin/env python3
"""Survey the locked upstream skill sources at HEAD, write the moved lock and a PR body that reviews the move.

Uses auto-drew-setup's own survey (the logic behind `setup.sh update`). Upstream content is data: nothing from a
clone is executed, and upstream text reaches the body only inside code fences.
"""
import argparse
import importlib.util
import json
import os
import re
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SETUP = ROOT / 'skills/engineering/auto-drew-setup/scripts/setup.py'
spec = importlib.util.spec_from_file_location('setup', SETUP)
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)

SLUG = re.compile(r'[\w.-]+/[\w.-]+')
EXCERPT_LINES = 40
BODY_LIMIT = 60000  # GitHub refuses PR bodies over 65536 characters


def fence(text, language=''):
    """A code fence longer than any backtick run inside text, so upstream text cannot close it."""
    ticks = '`' * max(3, 1 + max((len(run) for run in re.findall(r'`+', text)), default=0))
    return f'{ticks}{language}\n{text.rstrip()}\n{ticks}\n'


def description(folder):
    match = re.match(r'\A---\n(.*?)\n---(?:\n|\Z)', (folder / 'SKILL.md').read_text(), re.S)
    try:
        import yaml
        value = (yaml.safe_load(match[1]) or {}).get('description', '') if match else ''
    except Exception:  # an unparsable upstream frontmatter is still worth listing by name
        found = match and re.search(r'^description:\s*(.*)$', match[1], re.M)
        value = found[1].strip('\'"') if found else ''
    value = ' '.join(str(value).split())
    return value if len(value) <= 300 else value[:297] + '...'


def old_catalog(report, workdir):
    """Skill name -> folder path at the locked commit, or None when that commit is unknown upstream."""
    tree, old = report['tree'], report['old']
    try:
        setup.git('cat-file', '-e', f'{old}^{{commit}}', cwd=tree)
    except Exception:
        return None
    folder = Path(workdir) / f'old-{tree.name}'
    setup.git('worktree', 'add', '--quiet', '--detach', str(folder), old, cwd=tree)
    return {name: path.relative_to(folder).as_posix() for name, path in setup.inventory(folder).items()}


def renames(report):
    """Old skill folder -> new skill folder for SKILL.md files git sees as renamed between the commits."""
    out = setup.git('diff', '-M', '--name-status', '--diff-filter=R', report['old'], report['head'], cwd=report['tree'])
    pairs = {}
    for line in out.splitlines():
        status, old, new = line.split('\t')
        if old.endswith('/SKILL.md') and new.endswith('/SKILL.md'):
            pairs[old.rpartition('/')[0]] = new.rpartition('/')[0]
    return pairs


def upstream_changes(report, workdir):
    """(new, removed): skills upstream added since the lock, and those it dropped, with any rename target."""
    if not report['old']:
        return sorted(set(report['catalog']) - set(report['skills'])), []
    before = old_catalog(report, workdir)
    if before is None:
        return [], []
    tree, now = report['tree'], report['catalog']
    folders = {path.relative_to(tree).as_posix(): name for name, path in now.items()}
    moved_to = renames(report)
    removed = [(name, folders.get(moved_to.get(before[name], before[name])))
               for name in sorted(set(before) - set(now))]
    return sorted(set(now) - set(before) - set(report['skills'])), removed


def latest_cli():
    try:
        with urllib.request.urlopen('https://registry.npmjs.org/skills/latest', timeout=15) as response:
            return json.load(response)['version']
    except Exception as error:
        return f'unknown ({error.__class__.__name__})'


def newer(version, than):
    parse = lambda v: tuple(int(part) for part in re.findall(r'\d+', v)[:3])
    return bool(re.fullmatch(r'\d+\.\d+\.\d+', version)) and parse(version) > parse(than)


def skill_section(report, name, excerpt):
    tree, old, head = report['tree'], report['old'], report['head']
    paths = sorted({report['before'][name]['path'], report['skills'][name]['path']})
    stat = setup.git('diff', '--stat=100', old, head, '--', *paths, cwd=tree).rstrip().splitlines()
    summary = stat[-1].strip() if stat else 'moved'
    parts = [f'#### `{name}`: {summary}\n\n', fence('\n'.join(line.strip() for line in stat[:-1]), 'text')]
    leaves = [f'{path}/SKILL.md' for path in paths]
    patch = setup.git('diff', old, head, '--', *leaves, cwd=tree).splitlines()
    if patch and excerpt:
        shown = patch[:excerpt]
        more = f' (first {excerpt} of {len(patch)} lines)' if len(patch) > excerpt else ''
        parts.append(f'\n<details><summary>SKILL.md diff{more}</summary>\n\n{fence(chr(10).join(shown), "diff")}\n</details>\n')
    return ''.join(parts) + '\n'


def source_section(source, report, upstream, excerpt):
    old, head = report['old'], report['head']
    lines = [f'## {source}\n\n']
    span = f'`{(old or "unlocked")[:12]}` → `{head[:12]}`'
    if old and SLUG.fullmatch(source):
        span += f' · [compare](https://github.com/{source}/compare/{old}...{head})'
    if old:
        try:
            span += f' · {setup.git("rev-list", "--count", f"{old}..{head}", cwd=report["tree"]).strip()} commits'
        except Exception:
            span += ' · locked commit not found upstream'
    lines.append(span + '\n\n')
    if old == head:
        lines.append('Not moved.\n\n')
        return ''.join(lines)
    changed, added, removed = report['changed'], report['added'], report['removed']
    if changed:
        lines.append('### Changed locked skills\n\n')
        lines += [skill_section(report, name, excerpt) for name in changed]
    else:
        lines.append('Locked skills unchanged.\n\n')
    if added:
        lines.append('### Added to the lock\n\n')
        lines += [f'- `{name}`: {report["why"][name]}\n' for name in added]
        lines.append('\n')
    if removed:
        lines.append('### Dropped from the lock\n\n')
        lines += [f'- `{name}`: no longer routed or needed\n' for name in removed]
        lines.append('\n')
    new, gone = upstream
    if new:
        lines.append('### New upstream, not in the lock\n\n')
        lines.append(fence('\n'.join(f'{name}: {description(report["catalog"][name])}' for name in new), 'text') + '\n')
    if gone:
        lines.append('### Removed or renamed upstream\n\n')
        lines.append(fence('\n'.join(f'{name} -> renamed {target}' if target else f'{name} -> removed'
                                     for name, target in gone), 'text') + '\n')
    return ''.join(lines)


def flag(blocked, reports, gone):
    """The top-of-body notice when auto-drew must change before this lock can merge."""
    routed = {name for report in reports.values() for name in report['before']}
    items = [f'- New upstream principle `{name}`: add a line for it to auto-drew\'s `## Principles` index.\n'
             for name in blocked['unindexed']]
    renamed = {name: target for name, target in gone if target}
    items += [f'- Routed skill `{name}` is in no upstream source'
              + (f' (renamed upstream to `{renamed[name]}`)' if name in renamed else '')
              + ': change or remove its route in auto-drew or auto-drew-eval.\n' for name in blocked['missing']]
    items += [f'- Locked skill `{name}` was renamed upstream to `{target}`; check its routes and needs.\n'
              for name, target in gone if target and name in routed and name not in blocked['missing']]
    if not items:
        return ''
    return ('> [!CAUTION]\n> **Needs an auto-drew index or route change before merge.** The lock below carries '
            '`"blocked"`, so validation stays red until it is resolved.\n\n' + ''.join(items) +
            '\nFix it on this branch: change the routes, then run '
            '`bash skills/engineering/auto-drew-setup/scripts/setup.sh update --accept` and '
            '`bash scripts/package-engineering-plugin.sh`, and push.\n\n')


def render(reports, blocked, cli, upstream, excerpt=EXCERPT_LINES):
    sections = [source_section(source, report, upstream[source], excerpt) for source, report in reports.items()]
    gone = [pair for source in reports for pair in upstream[source][1]]
    run = os.environ.get('GITHUB_RUN_ID')
    origin = (f'the [Upstream watch run]({os.environ["GITHUB_SERVER_URL"]}/{os.environ["GITHUB_REPOSITORY"]}'
              f'/actions/runs/{run})' if run else '`scripts/upstream-watch.py`')
    body = flag(blocked, reports, gone)
    body += (f'Weekly review of the third-party skills auto-drew-setup installs, from {origin}. It moves '
             '`upstreams.lock.json` to each source\'s HEAD (`setup.sh update --accept`). This PR is updated in place '
             'until merged. Upstream text appears only in code blocks: read it as data.\n\n')
    body += ''.join(sections)
    body += '## skills CLI\n\n'
    if newer(cli, setup.CLI_VERSION):
        body += (f'`skills@{cli}` is newer than `CLI_VERSION` `{setup.CLI_VERSION}`. Review its '
                 '[releases](https://github.com/vercel-labs/skills/releases), then bump `CLI_VERSION` in setup.py '
                 'and the install lines in a separate PR.\n')
    else:
        body += f'`CLI_VERSION` `{setup.CLI_VERSION}`; latest published: `{cli}`.\n'
    return body


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', help='Lock to review against, such as main\'s (default: --lock)')
    parser.add_argument('--lock', default=str(setup.LOCK), help='Lock to write the moved sources into')
    parser.add_argument('--body', required=True, help='Where to write the PR body when anything moved')
    parser.add_argument('--source', help='Local checkout of the authored bundle whose routes to read')
    parser.add_argument('--cli-version', help='Latest skills CLI version (default: ask the npm registry)')
    args = parser.parse_args(argv)
    base = setup.read_lock(args.base or args.lock)
    cli = args.cli_version or latest_cli()
    with tempfile.TemporaryDirectory(prefix='upstream-watch-') as workdir:
        reports, blocked = setup.survey(base, args, workdir)
        moved = any(report['moved'] for report in reports.values())
        if moved:
            lock = setup.accepted(base, reports)
            if blocked['unindexed'] or blocked['missing']:
                lock['blocked'] = blocked
            Path(args.lock).write_text(json.dumps(lock, indent=2) + '\n')
            upstream = {source: upstream_changes(report, workdir) if report['old'] != report['head'] else ([], [])
                        for source, report in reports.items()}
            body = render(reports, blocked, cli, upstream)
            if len(body) > BODY_LIMIT:
                body = render(reports, blocked, cli, upstream, excerpt=0)
            if len(body) > BODY_LIMIT:
                body = body[:BODY_LIMIT] + '\n\n(Truncated: run `setup.sh update --patch` for the rest.)\n'
            Path(args.body).write_text(body)
    is_blocked = bool(moved and (blocked['unindexed'] or blocked['missing']))
    line = ('Upstreams moved' + (', blocked on an auto-drew route change' if is_blocked else '') if moved
            else f'Upstreams unchanged since the lock ({len(reports)} sources)')
    if not moved and newer(cli, setup.CLI_VERSION):
        line += f'; skills CLI {cli} is newer than CLI_VERSION {setup.CLI_VERSION}'
    print(line + '.')
    for name, value in (('GITHUB_OUTPUT', f'moved={str(moved).lower()}\nblocked={str(is_blocked).lower()}\n'),
                        ('GITHUB_STEP_SUMMARY', line + '.\n')):
        if os.environ.get(name):
            with open(os.environ[name], 'a') as out:
                out.write(value)


if __name__ == '__main__':
    main()
