#!/usr/bin/env python3
"""Link a task TODO to a session and retain a content-addressed Markdown version.

With --residue, list what a task may have left behind in the checkout instead: extra worktrees,
merged or orphaned branches, untracked files and stashes. That mode reads only and removes nothing.

Both modes also report how much the private store holds for the project. Nothing in it expires:
when finished tasks pile up with no evaluation, or the project's store grows large, they print one
note suggesting an agent-eval review, after which agent-eval's store.py lists what can go.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

# The checkout may be an agent's work, so its Git configuration is not trusted: every call turns off
# the settings that make git run a program the repository names (as agent-eval's rework.py does).
# None of these commands computes a diff or blame, so no external diff or textconv can run; add
# --no-ext-diff --no-textconv before adding one that does. Filter drivers are turned off per call.
GIT_SAFE = ['--no-pager', '--no-optional-locks', '-c', 'core.fsmonitor=false', '-c', 'core.hooksPath=/dev/null',
            '-c', 'log.showSignature=false', '-c', 'status.submoduleSummary=false']
FILTER = re.compile(r'filter\.(.+)\.[a-z]+', re.S)
LISTED = 200
# When the store has piled up for one project: conservative defaults, overridden by --warn-unevaluated and --warn-mb.
WARN_UNEVALUATED = 10   # finished tasks with no score report
WARN_MB = 500           # megabytes (10**6 bytes) in the project's store directory
SCORE_REPORT = re.compile(r'(?:.+-)?score\.json')  # what agent-eval's `score --json` writes: score.json, <label>-score.json
CAPTURED = ('workspace', 'home', 'session')
BOX = re.compile(r'^\s*[-*+] \[([ xX])\]', re.M)
SNAPSHOT = re.compile(r'todo/[0-9a-f]{64}\.md')


def git(directory, *args):
    """Run git in directory with no program from its configuration: `git status` runs a filter's clean
    command, so each filter the configuration names is emptied, through the environment because a
    driver name may contain '='."""
    base = ['git', '-C', str(directory), *GIT_SAFE]
    try:
        names = subprocess.run([*base, 'config', '--name-only', '-z', '--get-regexp', r'^filter\.'],
                               capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout.split('\0')
        settings = [(f'filter.{driver}.{key}', value)
                    for driver in sorted({m.group(1) for m in map(FILTER.fullmatch, names) if m})
                    for key, value in [('clean', ''), ('smudge', ''), ('process', ''), ('required', 'false')]]
        env = dict(os.environ)
        first = int(env.get('GIT_CONFIG_COUNT') or 0)  # keep the caller's own settings; ours come later and win
        env['GIT_CONFIG_COUNT'] = str(first + len(settings))
        for index, (key, value) in enumerate(settings, first):
            env[f'GIT_CONFIG_KEY_{index}'], env[f'GIT_CONFIG_VALUE_{index}'] = key, value
        return subprocess.run([*base, *args], capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL)
    except OSError:
        return subprocess.CompletedProcess(args, 127, '', 'git is not available')


def project_identity(project):
    """Map a Git worktree to its main checkout so every worktree shares one task store."""
    project = project.expanduser().resolve()
    result = git(project, 'rev-parse', '--path-format=absolute', '--git-common-dir', '--show-toplevel')
    lines = result.stdout.splitlines()
    if result.returncode != 0 or len(lines) != 2:
        return project
    common, top = (Path(line).resolve() for line in lines)
    if not project.is_relative_to(top):
        return project
    main = common.parent if common.name == '.git' else common
    return main / project.relative_to(top)


def project_directory(project, store=None):
    """The project's directory in the store, shared by every task of the project."""
    project = project_identity(project)
    name = re.sub(r'[^a-zA-Z0-9._-]+', '-', project.name).strip('.-')[:64] or 'task'
    if name != project.name:
        name += '-' + hashlib.sha256(project.name.encode()).hexdigest()[:8]
    project_id = name + '-' + hashlib.sha256(str(project).encode()).hexdigest()[:8]
    return (store or Path.home() / '.agent/auto-drew').expanduser().resolve() / project_id


def task_directory(project, task_id, store=None):
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,63}', task_id):
        raise ValueError('Task id must be 1-64 lowercase letters/digits/hyphens')
    return project_directory(project, store) / task_id


def tree(path):
    """(bytes, whether a score report is inside) for a store directory, by lstat: no symlink is followed."""
    total, scored, captured = 0, False, set()
    for current, folders, files in os.walk(path):
        agents = current in captured
        if agents or 'observation.json' in files:  # an adapter run's workspace and home hold the agent's files
            captured.update(os.path.join(current, folder) for folder in folders if agents or folder in CAPTURED)
        for name in files:
            scored = scored or (not agents and bool(SCORE_REPORT.fullmatch(name)))
            try:
                total += os.lstat(os.path.join(current, name)).st_size
            except OSError:
                continue
    return total, scored


def finished(task):
    """Whether the task's latest retained TODO version ticks every box it has, and has one; None when unreadable."""
    try:
        record = json.loads((task / 'history.jsonl').read_text().splitlines()[-1])
        relative = record['snapshot']['path']
        if not isinstance(relative, str) or not SNAPSHOT.fullmatch(relative):
            return None
        boxes = BOX.findall((task / relative).read_text())
        return bool(boxes) and ' ' not in boxes
    except (OSError, ValueError, IndexError, KeyError, TypeError, UnicodeDecodeError):
        return None


def store_usage(directory, warn_unevaluated=WARN_UNEVALUATED, warn_mb=WARN_MB):
    """What the store holds for one project, and whether it has piled up. Reads only; nothing expires.

    A task is a directory holding history.jsonl. It is evaluated when an agent-eval score report is under it,
    which is where `session.py --history` puts the review of a task."""
    total, tasks, waiting = 0, 0, []
    entries = sorted(directory.iterdir()) if directory.is_dir() else []
    for entry in entries:
        if entry.is_symlink() or not entry.is_dir():
            total += entry.lstat().st_size
            continue
        size, scored = tree(entry)
        total += size
        if (entry / 'history.jsonl').is_file():
            tasks += 1
            if not scored and finished(entry):
                waiting.append(entry.name)
    reasons = []
    if len(waiting) >= warn_unevaluated:
        reasons.append(f'{len(waiting)} finished tasks have no evaluation (warn at {warn_unevaluated})')
    if total > warn_mb * 10 ** 6:
        reasons.append(f'the store holds {total / 10 ** 6:.0f} MB for this project (warn above {warn_mb:g})')
    return {'directory': str(directory), 'bytes': total, 'tasks': tasks,
            'unevaluated_finished': waiting[:LISTED], 'unevaluated_finished_count': len(waiting),
            'thresholds': {'unevaluated_finished': warn_unevaluated, 'megabytes': warn_mb},
            'pile_up': bool(reasons), 'reasons': reasons}


def pile_up_note(usage):
    """One line for stderr when the store has piled up; it never fails the command."""
    if not usage or not usage['pile_up']:
        return None
    return (f"Note: the private store has piled up ({'; '.join(usage['reasons'])}) in {usage['directory']}. "
            'Nothing expires: suggest an agent-eval review of the unevaluated tasks to the owner, then list what the '
            "review no longer needs with agent-eval's store.py cleanup and delete it only once they agree.")


def private_dir(path):
    """Create a store directory, and each missing parent, readable only by its owner, as agent-eval's are:
    the store holds session paths and ids."""
    for missing in reversed([p for p in [path, *path.parents] if not p.exists()]):
        missing.mkdir(mode=0o700, exist_ok=True)
        os.chmod(missing, 0o700)


def exposure(todo):
    """Whether git tracks or ignores the TODO; None when it is not in a Git checkout. Reported without a
    warning: task state may be committed with the work, because evaluations read it from branches."""
    tracked = git(todo.parent, 'ls-files', '--error-unmatch', '--', todo.name).returncode
    ignored = git(todo.parent, 'check-ignore', '-q', '--', todo.name).returncode
    if tracked not in (0, 1) or ignored not in (0, 1):
        return {'todo_tracked': None, 'todo_ignored': None}
    return {'todo_tracked': tracked == 0, 'todo_ignored': ignored == 0}


def default_branch(top):
    """The ref branches are merged into: the remote's HEAD, else a local main or master."""
    remote = git(top, 'symbolic-ref', '--quiet', '--short', 'refs/remotes/origin/HEAD')
    if remote.returncode == 0 and remote.stdout.strip():
        return remote.stdout.strip()
    for name in ['main', 'master']:
        if git(top, 'rev-parse', '--verify', '--quiet', f'refs/heads/{name}').returncode == 0:
            return name
    return None


def residue(project, todo=None, store=None, warn_unevaluated=WARN_UNEVALUATED, warn_mb=WARN_MB):
    """List candidates a task may have left: never removes anything, and cannot say whose each one is."""
    project = project.expanduser().resolve()
    found = git(project, 'rev-parse', '--show-toplevel')
    if found.returncode != 0:
        raise ValueError(f'{project} is not in a Git checkout')
    top = Path(found.stdout.strip()).resolve()
    worktrees, entry = [], {}
    for line in git(top, 'worktree', 'list', '--porcelain').stdout.splitlines() + ['']:
        if not line:
            if entry:
                worktrees.append(entry)
            entry = {}
            continue
        key, _, value = line.partition(' ')
        if key == 'worktree':
            entry = {'path': value, 'branch': None, 'locked': False}
        elif key == 'branch':
            entry['branch'] = value.removeprefix('refs/heads/')
        elif key == 'locked':
            entry['locked'] = True
            if value:
                entry['lock_reason'] = value
        elif key in ('bare', 'prunable'):
            entry[key] = True
    extra = []
    for entry in worktrees[1:]:  # the first is the main checkout
        path = Path(entry['path'])
        if not path.is_dir():
            entry['state'] = 'missing'
        else:
            status = git(path, 'status', '--porcelain', '--ignore-submodules=all')
            entry['state'] = 'unknown' if status.returncode else 'dirty' if status.stdout.strip() else 'clean'
        entry['current'] = path.resolve() == top
        extra.append({k: entry[k] for k in ['path', 'branch', 'state', 'locked', 'lock_reason', 'prunable', 'current'] if k in entry})
    base = default_branch(top)
    merged = set()
    if base:
        merged = set(git(top, 'for-each-ref', '--merged', base, '--format=%(refname:short)', 'refs/heads').stdout.splitlines())
    branches = []
    rows = git(top, 'for-each-ref', '--format=%(refname:short)%00%(upstream:track)%00%(worktreepath)', 'refs/heads').stdout
    for row in rows.splitlines():
        name, track, checked_out = (row.split('\0') + ['', ''])[:3]
        reasons = (['merged'] if name in merged and name != base.split('/', 1)[-1] else []) + (['upstream gone'] if track == '[gone]' else [])
        if reasons:
            branches.append({'name': name, 'reasons': reasons, 'worktree': checked_out or None})
    exclude = []
    if todo is not None:
        folder = todo.expanduser().resolve().parent
        if folder.is_relative_to(top) and folder != top:
            exclude = [f':(exclude,top){folder.relative_to(top).as_posix()}/']
    untracked = [p for p in git(top, 'ls-files', '--others', '--exclude-standard', '-z', '--', ':(top)', *exclude).stdout.split('\0') if p]
    stashes = git(top, 'stash', 'list', '--format=%H').stdout.splitlines()
    return {'checkout': str(top), 'default_branch': base, 'worktrees': extra, 'branches': branches,
            'untracked': untracked[:LISTED], 'untracked_count': len(untracked), 'stashes': len(stashes),
            'store': safe_usage(project, store, warn_unevaluated, warn_mb),
            'note': 'Candidates only. Remove what you created that nothing delivers or cites; leave the rest.'}


def safe_usage(project, store, warn_unevaluated, warn_mb):
    """The store report, or None when the store cannot be read: it informs and never fails the command."""
    try:
        return store_usage(project_directory(project, store), warn_unevaluated, warn_mb)
    except (OSError, ValueError):
        return None


def session_identity(path, format):
    lines = path.read_text().splitlines()
    for line in lines:
        if not line.strip():
            continue
        row = json.loads(line)
        if not isinstance(row, dict):
            raise ValueError('Session record must be an object')
        if format == 'rollout' and row.get('type') == 'session_meta':
            payload = row.get('payload', {})
            identity = payload.get('id') or payload.get('session_id')
        elif format == 'exec' and row.get('type') == 'thread.started':
            identity = row.get('thread_id')
        elif format == 'claude' and 'sessionId' in row:
            # Claude Code: every transcript record carries sessionId (subagent files carry the parent's).
            identity = row.get('sessionId')
        elif format == 'copilot' and row.get('type') == 'session.start':
            # Copilot CLI: the event log opens with session.start, whose data names the session.
            data = row.get('data')
            identity = data.get('sessionId') if isinstance(data, dict) else None
        else:
            continue
        if not isinstance(identity, str) or not identity.strip():
            raise ValueError('Session metadata has no id')
        return identity, len(lines)
    raise ValueError('No session id found in the specified format')


def shown(path):
    """A path as the TODO records it: under the home directory as ~/..., so a committed TODO names no user."""
    try:
        return '~/' + path.relative_to(Path.home().resolve()).as_posix()
    except ValueError:
        return str(path)


def unshown(text):
    """The path a TODO records, with ~/ read against the same home directory shown() used."""
    path = Path.home().resolve() / text[2:] if text.startswith('~/') else Path(text)
    return path.resolve()


def checkpoint(todo, session, format, project, task_id, reason, store=None, from_line=None,
               warn_unevaluated=WARN_UNEVALUATED, warn_mb=WARN_MB):
    todo, session = [p.expanduser().resolve() for p in [todo, session]]
    project = project_identity(project)
    directory = task_directory(project, task_id, store)
    history = directory / 'history.jsonl'
    text = todo.read_text()
    match = re.search(r'^Task ID: `([^`]+)`[ \t]*$', text, re.M)
    if match and match.group(1) != task_id:
        raise ValueError('TODO belongs to another task; keep its state and use a separate TODO')
    binding = re.search(r'^Task history: \[history.jsonl\]\(<(.+)>\)[ \t]*$', text, re.M)
    if binding and unshown(binding.group(1)) != history:
        raise ValueError('TODO is bound to another history; reuse its project/store instead of silently forking')
    identity, through_line = session_identity(session, format)
    if from_line is not None and (from_line < 1 or from_line > through_line):
        raise ValueError('From-line must identify an existing session line')
    if not reason.strip():
        raise ValueError('Checkpoint needs a reason')
    if history.exists():
        for line in history.read_text().splitlines():
            record = json.loads(line)
            if not isinstance(record, dict) or record.get('schema_version') != 1 or record.get('task_id') != task_id or record.get('project') != str(project):
                raise ValueError('History contains another task/project or an unsupported record')
    if not match:
        text = f'Task ID: `{task_id}`\n' + text
    if not binding:
        text = f'Task history: [history.jsonl](<{shown(history)}>)\n' + text
    link = f'- `{identity}`: [session](<{shown(session)}>) ({format})'
    recorded = {f'- `{identity}`: [session](<{place}>) ({format})' for place in (session, shown(session))}
    if not recorded & set(text.splitlines()):
        if not re.search(r'^## Sessions[ \t]*$', text, re.M):
            text = text.rstrip() + '\n\n## Sessions\n'
        text = re.sub(r'(^## Sessions[ \t]*$)', lambda m: m.group(1) + '\n' + link, text, count=1, flags=re.M)
    data = (text.rstrip() + '\n').encode()
    digest = hashlib.sha256(data).hexdigest()
    relative = Path('todo') / (digest + '.md')
    snapshot = directory / relative
    if snapshot.exists() and snapshot.read_bytes() != data:
        raise ValueError('Existing snapshot content does not match its hash')
    private_dir(snapshot.parent)
    if not snapshot.exists():
        with os.fdopen(os.open(snapshot, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as stream:
            stream.write(data)
    # One writer per task. The snapshot is retained before the active state changes.
    todo.write_bytes(data)
    record = {'schema_version': 1, 'task_id': task_id, 'project': str(project),
              'recorded_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
              'reason': reason, 'active_todo': str(todo),
              'session': {'id': identity, 'path': str(session), 'format': format,
                          'from_line': from_line, 'captured_through_line': through_line},
              'snapshot': {'path': relative.as_posix(), 'sha256': digest}}
    with os.fdopen(os.open(history, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600), 'a') as stream:
        stream.write(json.dumps(record, sort_keys=True) + '\n')
    return {'history': str(history), 'snapshot': str(snapshot), 'session_id': identity, **exposure(todo),
            'store': safe_usage(project, store, warn_unevaluated, warn_mb)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--residue', action='store_true',
                        help='List leftover worktrees, branches, untracked files and stashes; read-only')
    parser.add_argument('--todo', type=Path)
    parser.add_argument('--session', type=Path)
    parser.add_argument('--format', choices=['rollout', 'exec', 'claude', 'copilot'], default='rollout')
    parser.add_argument('--project', type=Path, default=Path.cwd())
    parser.add_argument('--task-id')
    parser.add_argument('--reason')
    parser.add_argument('--store', type=Path)
    parser.add_argument('--from-line', type=int, help='Known task-start line in this session; omit rather than guess')
    parser.add_argument('--warn-unevaluated', type=int, default=WARN_UNEVALUATED, metavar='N',
                        help=f'Note a pile-up at N finished tasks with no evaluation (default {WARN_UNEVALUATED})')
    parser.add_argument('--warn-mb', type=float, default=WARN_MB, metavar='MB',
                        help=f"Note a pile-up above MB megabytes in the project's store (default {WARN_MB})")
    args = parser.parse_args()
    if args.warn_unevaluated < 1 or args.warn_mb <= 0:
        parser.error('--warn-unevaluated and --warn-mb take positive numbers')
    if args.residue:
        try:
            found = residue(args.project, args.todo, args.store, args.warn_unevaluated, args.warn_mb)
        except (ValueError, OSError) as error:
            parser.exit(2, f'{error}\n')
        if note := pile_up_note(found['store']):
            print(note, file=sys.stderr)
        print(json.dumps(found, indent=1))
        return
    missing = [f'--{name.replace("_", "-")}' for name in ['todo', 'session', 'task_id', 'reason'] if getattr(args, name) is None]
    if missing:
        parser.error(f'a checkpoint needs {", ".join(missing)}')
    try:
        result = checkpoint(args.todo, args.session, args.format, args.project, args.task_id, args.reason,
                            args.store, args.from_line, args.warn_unevaluated, args.warn_mb)
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.exit(2, f'{error}\n')
    if note := pile_up_note(result['store']):
        print(note, file=sys.stderr)
    print(json.dumps(result))


if __name__ == '__main__':
    main()
