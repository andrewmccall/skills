#!/usr/bin/env python3
"""Measure rework: lines of each target commit rewritten by a later fix commit within N days.

Blames the lines every later fix commit changed (at the fix's first parent) and
attributes them to the first-parent commit that introduced them. Read-only.

The repository may have been written by the agent under review, so its Git
configuration is treated as hostile: every call turns off the settings that make
git run a program the repository names.
"""
import argparse
import collections
import datetime
import json
import re
import subprocess
import sys
from pathlib import Path

FIX = r'^(fix|perf)(\([^)]*\))?!?:'
EXCLUDE = r'(\.md$|^docs/|CHANGELOG|(^|/)package-lock\.json$|\.lock$|go\.sum$|\.snap$)'


# Repository configuration can name programs for git to run: a file-system monitor, hooks,
# a signature verifier, and (per attribute) an external diff or text converter.
SAFE = ['-c', 'core.fsmonitor=false', '-c', 'core.hooksPath=/dev/null', '-c', 'log.showSignature=false']
PLAIN = ['--no-ext-diff', '--no-textconv']  # for commands that produce a diff or a blame


def git(repo, *args):
    return subprocess.run(['git', '-C', str(repo), *SAFE, *args], capture_output=True, text=True, check=True).stdout


def first_parent_log(repo, ref):
    rows = git(repo, 'log', '--first-parent', '--format=%H%x00%cI%x00%s', ref).splitlines()
    commits = [dict(zip(['hash', 'time', 'subject'], row.split('\0', 2))) for row in rows]
    for commit in commits:
        commit['at'] = datetime.datetime.fromisoformat(commit['time'])
    return commits[::-1]


def changed_lines(repo, fix, exclude):
    """(path, start, count) of lines the fix removed or replaced, in its first parent."""
    file = None
    for line in git(repo, 'diff', *PLAIN, '-U0', '-M', '--no-color', fix + '^', fix).splitlines():
        if line.startswith('--- '):
            file = line[6:] if line.startswith('--- a/') else None
        match = re.match(r'@@ -(\d+)(?:,(\d+))? ', line)
        if match and file and not re.search(exclude, file):
            start, count = int(match.group(1)), int(match.group(2) or 1)
            if count:
                yield file, start, count


def rework(repo, days, ref='HEAD', targets=None, since=None, fix_pattern=FIX, exclude=EXCLUDE,
           min_lines=3, as_of=None):
    commits = first_parent_log(repo, ref)
    by_hash = {c['hash']: c for c in commits}
    if targets:
        resolved = [git(repo, 'rev-parse', '--verify', t + '^{commit}').strip() for t in targets]
        missing = [t for t, h in zip(targets, resolved) if h not in by_hash]
        if missing:
            raise ValueError('Targets must be first-parent commits of the ref: ' + ', '.join(missing))
        chosen = [by_hash[h] for h in dict.fromkeys(resolved)]
    else:
        start = datetime.datetime.fromisoformat(since) if since else None
        if start and start.tzinfo is None:
            start = start.replace(tzinfo=datetime.timezone.utc)
        chosen = [c for c in commits if not start or c['at'] >= start]
    window = datetime.timedelta(days=days)
    as_of = as_of or datetime.datetime.now(datetime.timezone.utc)
    wanted = {c['hash'] for c in chosen}
    rewritten = collections.defaultdict(collections.Counter)
    span = (min(c['at'] for c in chosen), max(c['at'] for c in chosen) + window) if chosen else None
    for fix in commits[1:]:  # the root commit has no parent to blame
        if not span or not span[0] < fix['at'] <= span[1] or not re.match(fix_pattern, fix['subject']):
            continue
        for file, start, count in changed_lines(repo, fix['hash'], exclude):
            blame = git(repo, 'blame', *PLAIN, '--first-parent', '-l', '-s', '-L', f'{start},+{count}',
                        fix['hash'] + '^', '--', file)
            for line in blame.splitlines():
                origin = line.split()[0].lstrip('^')
                if origin in wanted and origin != fix['hash'] and fix['at'] - by_hash[origin]['at'] <= window:
                    rewritten[origin][fix['hash']] += 1
    rows = []
    for commit in chosen:
        fixes = [{'hash': h, 'subject': by_hash[h]['subject'], 'time': by_hash[h]['time'], 'lines': n}
                 for h, n in rewritten[commit['hash']].most_common()]
        rows.append({'hash': commit['hash'], 'subject': commit['subject'], 'time': commit['time'],
                     'window_complete': as_of >= commit['at'] + window,
                     'reworked': any(f['lines'] >= min_lines for f in fixes), 'fixes': fixes})
    complete = [r for r in rows if r['window_complete']]
    return {'schema_version': 1, 'repository': str(Path(repo).resolve()), 'ref': ref, 'days': days,
            'min_lines': min_lines, 'fix_pattern': fix_pattern, 'exclude': exclude,
            'as_of': as_of.isoformat(),
            'summary': {'targets': len(rows), 'reworked': sum(r['reworked'] for r in rows),
                        'window_complete': len(complete),
                        'rework_share': (sum(r['reworked'] for r in complete) / len(complete)) if complete else None},
            'commits': rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--repo', type=Path, default=Path.cwd())
    parser.add_argument('--ref', default='HEAD', help='Branch whose first-parent history holds the targets and fixes')
    parser.add_argument('--commit', action='append', default=[], help='Target commit (repeat); default: every commit since --since')
    parser.add_argument('--since', help='ISO date of the first target when --commit is not given')
    parser.add_argument('--days', type=float, default=14, help='Rework window after each target')
    parser.add_argument('--min-lines', type=int, default=3, help='Lines one fix must rewrite to count as rework')
    parser.add_argument('--fix-pattern', default=FIX, help='Regex for fix commit subjects')
    parser.add_argument('--exclude', default=EXCLUDE, help='Regex for paths to ignore')
    parser.add_argument('--output', type=Path, help='Write JSON here instead of stdout')
    args = parser.parse_args()
    try:
        result = rework(args.repo, args.days, args.ref, args.commit, args.since, args.fix_pattern,
                        args.exclude, args.min_lines)
    except (ValueError, subprocess.CalledProcessError, OSError) as error:
        parser.exit(2, f'{getattr(error, "stderr", None) or error}\n')
    text = json.dumps(result, indent=2) + '\n'
    if args.output:
        args.output.write_text(text)
    else:
        sys.stdout.write(text)


if __name__ == '__main__':
    main()
