#!/usr/bin/env python3
"""The slow, weekly improvement cycle: run the existing read-only commands for one store and write a digest that
ends in proposals for the owner, never in a change.

weekly          Lists new unreviewed sessions for the owner to pick, rescores rework where the owner recorded a merge,
                reads saturation and the ledger, reminds about judge probes, screens changed skills for cost, lists
                upstream lock changes with their ablation, reports where the store has piled up, and writes
                <store>/cycles/<date>/digest.md and digest.json.
plan            What weekly would do, printed; nothing is run or written.
print-schedule  Prints a cron line, a launchd agent or a systemd user timer that runs weekly; installs nothing.

The cycle reviews nothing, judges nothing, edits no skill or harness, registers nothing and sends nothing anywhere.
Anything that launches an agent (a trigger probe) runs only with --run-probes and a --max-runs budget. Standard
library only. See references/schedule.md.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys

sys.dont_write_bytecode = True  # importing a sibling script must leave no cache in the installed skill
from pathlib import Path  # noqa: E402

SCRIPTS = Path(__file__).resolve().parent
DEFAULT_STORE = '.agent/agent-eval'  # under the home directory, as in evaluate.py
STATE = 'state.json'
DAYS = 14                 # rework window after a merge, as rework.py
JUDGE_AGE_DAYS = 30       # judge probes older than this earn a reminder; an inference, no source sets it
FLIP_RATE = 0.2           # a pooled judge flip rate above this earns a reminder; an inference
FIRST_WINDOW_DAYS = 7     # with no earlier cycle, "since the last cycle" means the last week
# Never handed to any command the cycle runs: they usually open more than any one tool needs.
WITHHELD = ('GH_TOKEN', 'GITHUB_TOKEN')
GIT_SAFE = ['-c', 'core.fsmonitor=false', '-c', 'core.hooksPath=/dev/null', '-c', 'log.showSignature=false']
SKIP_DIRS = {'__pycache__', '.git', 'node_modules'}
KINDS = ('cron', 'launchd', 'systemd')
LABEL = 'local.agent-eval.weekly-cycle'
UNIT = 'agent-eval-weekly-cycle'
WEEKDAYS = ('Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat')


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc)


def instant(value):
    at = datetime.datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
    return (at if at.tzinfo else at.replace(tzinfo=datetime.timezone.utc)).astimezone(datetime.timezone.utc)


def python():
    return str(Path(sys.executable).resolve())


def script(name):
    return [python(), '-B', str(SCRIPTS / name)]


def sibling(name):
    """Import a sibling script as a module, for reading only."""
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    return __import__(name)


def private_dir(path):
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def private_write(path, text):
    private_dir(path.parent)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, 'w') as stream:
        stream.write(text)


def shown(argv):
    return ' '.join(shlex.quote(str(part)) for part in argv)


def fence(text):
    ticks = '`' * max(3, 1 + max((len(run) for run in re.findall(r'`+', text)), default=0))
    return f'{ticks}\n{text.rstrip()}\n{ticks}'


def tree_digest(path):
    """SHA-256 over a directory's relative file names and bytes: changes when any file of a skill does."""
    sha = hashlib.sha256()
    for current, folders, files in os.walk(path):
        folders[:] = sorted(folder for folder in folders if folder not in SKIP_DIRS)
        for name in sorted(files):
            if name.endswith('.pyc'):
                continue
            file = Path(current) / name
            sha.update(file.relative_to(path).as_posix().encode() + b'\0')
            sha.update(hashlib.sha256(file.read_bytes()).digest())
    return sha.hexdigest()


# --------------------------------------------------------------------------------------------- running commands

class Runner:
    """Runs the cycle's commands, or in a plan only records them. Every command is listed in the digest."""

    def __init__(self, cycle_dir, dry_run, execute=None, environ=None):
        self.cycle_dir, self.dry_run = cycle_dir, dry_run
        self.execute = execute or subprocess.run
        source = os.environ if environ is None else environ
        self.environ = {key: value for key, value in source.items() if key not in WITHHELD}
        self.commands = []

    def run(self, step, argv, launches=0, timeout=900):
        """Run argv unless this is a plan. Returns (returncode, stdout) or None when not run."""
        argv = [str(part) for part in argv]
        entry = {'step': step, 'argv': argv, 'launches': launches, 'ran': False}
        self.commands.append(entry)
        if self.dry_run:
            entry['why_not'] = 'plan: nothing is run'
            return None
        log = private_dir(self.cycle_dir / 'logs') / f'{len(self.commands):02d}-{step}.log'
        try:
            done = self.execute(argv, capture_output=True, text=True, timeout=timeout, env=self.environ,
                                stdin=subprocess.DEVNULL)
            code, out, err = done.returncode, done.stdout or '', done.stderr or ''
        except (OSError, subprocess.TimeoutExpired) as error:
            code, out, err = None, '', f'{type(error).__name__}: {error}'
        private_write(log, f'$ {shown(argv)}\n--- exit {code}\n--- stdout\n{out}\n--- stderr\n{err}')
        entry.update({'ran': True, 'returncode': code, 'log': str(log)})
        if err.strip():
            entry['stderr_tail'] = err.strip().splitlines()[-5:]
        return code, out

    def list_only(self, step, argv, why):
        self.commands.append({'step': step, 'argv': [str(p) for p in argv], 'launches': 0, 'ran': False,
                              'why_not': why})


# ------------------------------------------------------------------------------------------------------ sessions

def sessions_section(runner, store, since):
    argv = [*script('intake.py'), '--store', store, 'list', '--unreviewed', '--since', since.isoformat(), '--json']
    result = runner.run('sessions', argv)
    section = {'title': 'Sessions to pick from', 'command': shown(argv),
               'note': 'Listed for the owner to pick; the cycle reviews, extracts and judges none of them.'}
    if result is None:
        return {**section, 'status': 'planned', 'sessions': []}
    code, out = result
    try:
        rows = json.loads(out) if code == 0 else None
    except ValueError:
        rows = None
    if rows is None:
        return {**section, 'status': 'error', 'sessions': [], 'error': f'intake.py list exited {code}'}
    keep = ('id', 'recorded_at', 'host', 'project', 'state', 'path', 'events')
    return {**section, 'status': 'ran', 'sessions': [{key: row.get(key) for key in keep} for row in rows]}


# -------------------------------------------------------------------------------------------------------- rework

def scored_tasks(store):
    """Task directories <store>/<project-id>/<task-id> holding at least one scored review run."""
    tasks = {}
    for score in sorted(store.glob('*/*/*/score.json')):
        task = score.parent.parent
        if task.parent.name in {'cycles', 'splits'}:
            continue
        tasks.setdefault(task, []).append(score.parent)
    return tasks


def evidence_project(runs):
    for run in runs:
        try:
            project = json.loads((run / 'evidence.json').read_text()).get('project')
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(project, str) and project:
            return project
    return None


def read_merge(task, project, now, days):
    """The owner's merge.json for a task, checked. Returns (record, problem, due)."""
    path = task / 'merge.json'
    try:
        record = json.loads(path.read_text())
    except (OSError, ValueError) as error:
        return None, f'merge.json is not readable JSON: {error}', False
    if not isinstance(record, dict) or not all(isinstance(record.get(key), str) and record[key].strip()
                                               for key in ('repository', 'commit', 'merged_at')):
        return None, 'merge.json needs repository, commit and merged_at as text', False
    try:
        merged = instant(record['merged_at'])
    except ValueError:
        return None, f"merged_at is not an ISO 8601 time: {record['merged_at']!r}", False
    repository = Path(record['repository']).expanduser()
    if not repository.is_absolute() or not repository.is_dir():
        return None, f'repository is not an existing absolute directory: {repository}', False
    if project is None:
        return None, 'no evidence.json in the task names its project, so merge.json cannot be checked against it', False
    identity = sibling('session').project_identity(repository)
    if identity != Path(project).expanduser().resolve():
        return None, f'repository {repository} is not the reviewed project {project}', False
    resolved = subprocess.run(['git', '-C', str(repository), *GIT_SAFE, 'rev-parse', '--verify', '--quiet',
                               record['commit'] + '^{commit}'], capture_output=True, text=True)
    if resolved.returncode != 0:
        return None, f"commit {record['commit']} does not resolve in {repository}", False
    record = {**record, 'commit': resolved.stdout.strip(), 'merged': merged}
    return record, None, now - merged >= datetime.timedelta(days=days)


def rework_section(runner, store, now, days):
    section = {'title': 'Rework rescore', 'days': days, 'ran': [], 'listed': [], 'refused': [], 'not_due': [],
               'note': f'Scored tasks with no rework.json yet. rework.py runs only where the owner wrote merge.json '
                       f'and the merge is at least {days} days old; every other task gets its command.'}
    stamp = now.strftime('%Y%m%dT%H%M%SZ')
    for task, runs in scored_tasks(store).items():
        if any(task.glob('*/rework.json')):
            continue
        name = f'{task.parent.name}/{task.name}'
        project = evidence_project(runs)
        output = task / f'rescore-{stamp}' / 'rework.json'
        if not (task / 'merge.json').exists():
            argv = [*script('rework.py'), '--repo', project or '<repository>', '--commit', '<merge-sha>',
                    '--days', f'{days:g}', '--output', output]
            runner.list_only('rework', argv, 'no merge.json: the merge commit is the owner\'s to name')
            section['listed'].append({'task': name, 'command': shown(argv),
                                      'why': f'no merge.json in {task}; write one, or run the command with the merge commit'})
            continue
        record, problem, due = read_merge(task, project, now, days)
        if problem:
            section['refused'].append({'task': name, 'why': problem})
            continue
        if not due:
            section['not_due'].append({'task': name, 'merged_at': record['merged'].isoformat(),
                                       'due': (record['merged'] + datetime.timedelta(days=days)).date().isoformat()})
            continue
        argv = [*script('rework.py'), '--repo', record['repository'], '--commit', record['commit'],
                '--days', f'{days:g}', '--output', output]
        if not runner.dry_run:
            private_dir(output.parent)
        result = runner.run('rework', argv)
        item = {'task': name, 'command': shown(argv), 'output': str(output)}
        if result is not None and result[0] == 0 and output.is_file():
            summary = json.loads(output.read_text())['summary']
            item.update({'status': 'ran', 'summary': summary})
        elif result is not None:
            item.update({'status': 'error', 'error': f'rework.py exited {result[0]}'})
        else:
            item['status'] = 'planned'
        section['ran'].append(item)
    section['status'] = 'ran' if section['ran'] else 'listed' if section['listed'] or section['refused'] else 'nothing due'
    return section


# ---------------------------------------------------------------------------------------------------- saturation

SATURATION = re.compile(r'Saturation: read (\d+) scored reports; (\d+) active cases passed every usable recorded run '
                        r'\(at least (\d+)\)(?:: (.*))?')


def saturation_section(runner, profile_arg, suite, ledger):
    section = {'title': 'Saturation and retirement candidates'}
    if suite is None:
        return {**section, 'status': 'skipped', 'why': 'no suite: pass --suite, or use a profile that names one'}
    argv = [*script('evaluate.py'), *(['--profile', profile_arg] if profile_arg else []), '--suite', suite,
            'validate', '--ledger', ledger]
    result = runner.run('saturation', argv)
    section['command'] = shown(argv)
    if result is None:
        return {**section, 'status': 'planned'}
    code, out = result
    found = SATURATION.search(out)
    if code != 0 or not found:
        return {**section, 'status': 'error', 'error': f'evaluate.py validate exited {code}', 'output': out.strip()}
    cases = re.findall(r'([^\s,]+) \((\d+) runs\)', found.group(4) or '')
    return {**section, 'status': 'ran', 'reports_read': int(found.group(1)), 'minimum_runs': int(found.group(3)),
            'saturated': [{'case': case, 'runs': int(runs)} for case, runs in cases],
            'note': 'Recommendation only: retire a saturated case (status retired with a retired_reason) or make it '
                    'harder. The cycle changes no suite.'}


# ---------------------------------------------------------------------------------------------------- judge probes

def judge_section(store, now, max_age_days, flip_rate):
    section = {'title': 'Judge recheck', 'max_age_days': max_age_days, 'flip_rate_threshold': flip_rate}
    packets = []
    for path in sorted(store.rglob('probes.json')):
        if 'cycles' in path.relative_to(store).parts[:1]:
            continue
        try:
            report = json.loads(path.read_text())
            at = datetime.datetime.fromtimestamp(path.stat().st_mtime, datetime.timezone.utc)
        except (OSError, ValueError):
            continue
        if not isinstance(report, dict):
            continue
        packets.append({'path': str(path), 'case_id': report.get('case_id'), 'written_at': at.isoformat(),
                        'age_days': round((now - at).total_seconds() / 86400, 1),
                        'judge_flip_rate': report.get('judge_flip_rate'),
                        'controls_wrong': report.get('controls_wrong', 0)})
    reminders = []
    if not packets:
        reminders.append('No judge probes in the store. Plant controls and a duplicate in the next blind packet '
                         '(blind.py pack --control-pass, --control-fail, --duplicate).')
    else:
        newest = min(packet['age_days'] for packet in packets)
        if newest > max_age_days:
            reminders.append(f'The newest judge probes are {newest:g} days old (more than {max_age_days:g}): probe '
                             'the judge again in the next blind packet.')
        for packet in packets:
            if packet['age_days'] > max_age_days:
                continue
            if packet['controls_wrong']:
                reminders.append(f"{packet['path']}: the judge got {packet['controls_wrong']} control(s) wrong; do not "
                                 'trust that packet\'s scores.')
            rate = packet['judge_flip_rate']
            if isinstance(rate, (int, float)) and rate > flip_rate:
                reminders.append(f"{packet['path']}: judge flip rate {rate:.2f} is above {flip_rate:g}; a difference "
                                 'no larger than it is not a finding.')
    return {**section, 'status': 'reminder' if reminders else 'ok', 'packets': packets, 'reminders': reminders}


# ----------------------------------------------------------------------------------------- triggers and cost

def query_files(values):
    found = {}
    for value in values:
        name, separator, path = value.partition('=')
        if not separator or not name or not path:
            raise ValueError(f'--probe-queries is NAME=PATH, not {value!r}')
        found[name] = Path(path).expanduser()
    return found


def triggers_section(runner, roots, previous, queries, options, budget):
    section = {'title': 'Trigger and cost check', 'changed': [], 'unchanged': 0, 'probes': []}
    if not roots:
        return {**section, 'status': 'skipped', 'why': 'no skill roots: pass --skills DIR (repeatable)'}, {}
    trigger = sibling('trigger')
    digests = {str(path): tree_digest(path) for path in trigger.skill_directories(roots)}
    changed = [path for path, digest in digests.items() if previous.get(path) != digest]
    section['unchanged'] = len(digests) - len(changed)
    section['changed'] = [{'skill': Path(path).name, 'path': path, 'new': path not in previous} for path in changed]
    if not changed:
        return {**section, 'status': 'nothing changed'}, digests
    screen = runner.cycle_dir / 'screen.json'
    argv = [*script('trigger.py'), 'screen', *(part for path in changed for part in ('--skills', path)),
            '--output', screen]
    result = runner.run('screen', argv)
    section['screen'] = {'command': shown(argv)}
    if result is not None:
        if result[0] == 0 and screen.is_file():
            report = json.loads(screen.read_text())
            section['screen'].update({'status': 'ran', 'report': str(screen), 'markdown': str(screen.with_suffix('.md')),
                                      'totals': report.get('totals'),
                                      'flags': {skill['name']: skill['flags'] for skill in report.get('skills', [])
                                                if skill.get('flags')}})
        else:
            section['screen'].update({'status': 'error', 'error': f'trigger.py screen exited {result[0]}'})
    else:
        section['screen']['status'] = 'planned'
    for path in changed:
        name = Path(path).name
        if name not in queries:
            section['probes'].append({'skill': name, 'status': 'no query file',
                                      'why': f'pass --probe-queries {name}=PATH to list or run its probe'})
            continue
        try:
            count = len(trigger.load_queries(queries[name]))
        except (ValueError, OSError) as error:
            section['probes'].append({'skill': name, 'status': 'error', 'why': f'query file: {error}'})
            continue
        runs = options['runs']
        cost = count * runs
        where = runner.cycle_dir / 'probes' / name
        argv = [*script('trigger.py'), 'probe', '--skill', path, '--host', options['host'] or '<host>',
                '--queries', queries[name], '--artifacts', where / 'artifacts', '--output', where / 'report.json',
                '--runs', runs, *(['--timeout', f"{options['timeout']:g}"] if options['timeout'] else []),
                *(['--bin', options['bin']] if options['bin'] else []),
                *(part for name_ in options['pass_env'] for part in ('--pass-env', name_)),
                *(['--', *options['host_args']] if options['host_args'] else [])]
        item = {'skill': name, 'launches': cost, 'command': shown(argv)}
        if not options['run']:
            runner.list_only('probe', argv, 'probes launch agents: run with --run-probes and --max-runs')
            section['probes'].append({**item, 'status': 'listed', 'why': 'not run: probes launch agents; '
                                      'add --run-probes, --probe-host and --max-runs'})
        elif cost > budget['max_runs'] - budget['used']:
            runner.list_only('probe', argv, 'over the run budget')
            section['probes'].append({**item, 'status': 'over budget',
                                      'why': f"{cost} launches; {budget['max_runs'] - budget['used']} left of --max-runs "
                                             f"{budget['max_runs']}"})
        else:
            budget['used'] += cost
            result = runner.run('probe', argv, launches=cost, timeout=max(3600, cost * (options['timeout'] or 600)))
            status = 'planned' if result is None else 'ran' if result[0] == 0 else 'error'
            entry = {**item, 'status': status}
            if status == 'ran':
                try:
                    report = json.loads((where / 'report.json').read_text())
                    entry.update({'report': str(where / 'report.json'), 'summary': report.get('summary'),
                                  'cost': report.get('cost')})
                except (OSError, ValueError) as error:
                    entry.update({'status': 'error', 'error': f'no readable probe report: {error}'})
            elif status == 'error':
                entry['error'] = f'trigger.py probe exited {result[0]}'
            section['probes'].append(entry)
    section['status'] = 'planned' if runner.dry_run else 'ran'
    return section, digests


# --------------------------------------------------------------------------------------------- upstream lock

def lock_entries(lock):
    """(source, skill) -> its locked entry and the source's commit, from a lock in sources/commit/skills form."""
    found = {}
    for source, value in ((lock or {}).get('sources') or {}).items():
        if not isinstance(value, dict):
            continue
        for name, entry in (value.get('skills') or {}).items():
            found[(source, name)] = {'commit': value.get('commit'), 'entry': entry if isinstance(entry, dict) else {}}
    return found


def lock_changes(old, new):
    """External skills a lock change touched: added, removed, or changed in content or path."""
    before, after = lock_entries(old), lock_entries(new)
    changes = []
    for key in sorted(set(before) | set(after)):
        source, name = key
        was, now = before.get(key), after.get(key)
        if was is None or now is None:
            kind = 'added' if was is None else 'removed'
        elif was['entry'] != now['entry']:
            kind = 'changed'
        elif not any(field in now['entry'] for field in ('computedHash', 'skillFolderHash')) and was['commit'] != now['commit']:
            kind = 'changed'  # no content hash to tell: a moved commit may have changed it
        else:
            continue
        changes.append({'source': source, 'skill': name, 'change': kind,
                        'from': was and was['commit'], 'to': now and now['commit'],
                        'path': (now or was)['entry'].get('path')})
    return changes


def ablation_proposal(change):
    """A draft proposal that tests whether the external skill earns its place: unregistered, the owner's to edit."""
    return {'schema_version': 1, 'decision': 'change',
            'reason': f"The upstream lock moved {change['skill']} from {change['source']} "
                      f"({(change['from'] or 'unlocked')[:12]} to {(change['to'] or '')[:12]}): test whether it still "
                      'earns its place against the harness without it.',
            'lessons': [],
            'decision_rule': {'skill': change['skill'], 'surface': 'presence', 'held_out': 'all',
                              'roles': 'external_skill'}}


def ablation_commands(scripts_dir='<agent-eval>/scripts', root='<cycle directory>', skill='<skill>'):
    """The local procedure for one external skill: no-skill arm twice, skill arm once, then a pre-registered compare.
    `root` holds ablations/<skill>/proposal.json, the draft the weekly cycle writes."""
    base = f'{root}/ablations/{skill}'
    adapter = f"python3 {scripts_dir}/adapter.py --host <host> --fixture <fixture>"
    evaluate = f'python3 {scripts_dir}/evaluate.py --suite <suite-with-cases-the-skill-serves>'
    return [
        f'# Edit {base}/proposal.json (held_out, reason), then register it before any run:',
        f'python3 {scripts_dir}/evaluate.py register --proposal {base}/proposal.json',
        f"{evaluate} run --label without --isolation '<what the agent could reach>' --output {base}/without.jsonl "
        f"--adapter '{adapter} --artifacts {base}/without'",
        f"{evaluate} run --label without-again --isolation '<same>' --output {base}/without-again.jsonl "
        f"--adapter '{adapter} --artifacts {base}/without-again'",
        f"{evaluate} run --label with --isolation '<same>' --output {base}/with.jsonl "
        f"--adapter '{adapter} --artifacts {base}/with --skill <skill-directory>'",
        '# Extract and judge every run (blind.py for the judge), score each, then:',
        f'python3 {scripts_dir}/evaluate.py compare --baseline {base}/without-score.json '
        f'--candidate {base}/with-score.json --noise-baseline {base}/without-again-score.json '
        f'--proposal {base}/proposal.json --report {base}/comparison.md --json {base}/comparison.json',
    ]


def ablation_markdown(changes, scripts_dir='<agent-eval>/scripts', root='<cycle directory>', limit=4000):
    """A Markdown section on the touched external skills and their local ablation; runs nothing."""
    if not changes:
        return 'No external skill changed in the lock.\n'
    lines = ['| Source | Skill | Change | Locked commit |', '|---|---|---|---|']
    for change in changes:
        span = f"`{(change['from'] or 'none')[:12]}` → `{(change['to'] or 'none')[:12]}`"
        lines.append(f"| `{change['source']}` | `{change['skill']}` | {change['change']} | {span} |")
    table = '\n'.join(lines)
    if len(table) > limit:
        table = table[:limit].rsplit('\n', 1)[0] + f'\n\n(Table cut at {limit} characters.)'
    trial = [change for change in changes if change['change'] != 'removed']
    text = table + '\n'
    if trial:
        text += ('\nA content change is a hypothesis about behaviour, not evidence. Test each changed or added skill '
                 'locally, with no-skill as the incumbent (`roles: external_skill`): `adopt` reads "keep the skill", '
                 '`keep` reads "remove it". Needs a suite whose cases exercise the skill, with fixtures, and a judge; '
                 'nothing here runs it.\n\n'
                 + fence('\n'.join(ablation_commands(scripts_dir, root))) + '\n')
    if len(trial) < len(changes):
        text += ('\nA skill left the lock: once it is gone, probe the triggering of the skills that remain, which no '
                 'longer compete with it.\n')
    return text


def git_lock_at(lock, before):
    """The lock file's content in its Git history as of `before`, or None."""
    folder = lock.parent
    found = subprocess.run(['git', '-C', str(folder), *GIT_SAFE, 'rev-list', '-1', f'--before={before.isoformat()}',
                            'HEAD', '--', lock.name], capture_output=True, text=True)
    revision = found.stdout.strip()
    if found.returncode != 0 or not revision:
        return None
    shown_ = subprocess.run(['git', '-C', str(folder), *GIT_SAFE, 'show', f'{revision}:./{lock.name}'],
                            capture_output=True, text=True)
    if shown_.returncode != 0:
        return None
    return json.loads(shown_.stdout), revision


def upstream_section(lock, state, since, runner, store):
    section = {'title': 'Upstream lock changes'}
    if lock is None:
        return {**section, 'status': 'skipped', 'why': 'no lock: pass --lock PATH to an upstream lock'}, None
    try:
        current = json.loads(lock.read_text())
    except (OSError, ValueError) as error:
        return {**section, 'status': 'error', 'error': f'{lock}: {error}'}, None
    snapshot = {'path': str(lock), 'sha256': hashlib.sha256(lock.read_bytes()).hexdigest(), 'content': current}
    previous = (state.get('lock') or {}) if (state.get('lock') or {}).get('path') == str(lock) else {}
    if previous.get('content') is not None:
        old, basis = previous['content'], 'the lock as the last cycle recorded it'
    else:
        try:
            found = git_lock_at(lock, since)
        except (OSError, ValueError):
            found = None
        if found is None:
            return {**section, 'status': 'baseline', 'lock': str(lock),
                    'why': 'no earlier cycle recorded this lock and Git has no version before the window: recorded '
                           'now, compared next cycle'}, snapshot
        old, basis = found[0], f'the lock in Git at {found[1][:12]}, before {since.isoformat()}'
    changes = lock_changes(old, current)
    section.update({'status': 'changed' if changes else 'unchanged', 'lock': str(lock), 'basis': basis,
                    'changes': changes})
    if changes and not runner.dry_run:
        for change in changes:
            if change['change'] == 'removed':
                continue
            target = runner.cycle_dir / 'ablations' / re.sub(r'[^\w.-]+', '-', change['skill']) / 'proposal.json'
            private_write(target, json.dumps(ablation_proposal(change), indent=2) + '\n')
            change['draft_proposal'] = str(target)
    section['markdown'] = ablation_markdown(changes, str(SCRIPTS), str(runner.cycle_dir))
    return section, snapshot


# -------------------------------------------------------------------------------------------------------- ledger

def ledger_section(ledger, since):
    section = {'title': 'Ledger', 'ledger': str(ledger),
               'command': shown([*script('evaluate.py'), 'ledger', '--ledger', ledger])}
    evaluate = sibling('evaluate')
    try:
        entries = evaluate.read_ledger(ledger)
    except (ValueError, OSError) as error:
        return {**section, 'status': 'error', 'error': str(error)}
    decided = {entry['proposal_sha256'] for entry in entries if entry['type'] == 'verdict'}
    open_ = [{'proposal': entry['proposal_sha256'][:12], 'skill': entry['skill'], 'surface': entry['surface'],
              'roles': entry.get('roles', 'change'), 'registered_at': entry['recorded_at'], 'path': entry.get('proposal')}
             for entry in entries if entry['type'] == 'registration' and entry['proposal_sha256'] not in decided]
    recent = [{'proposal': entry['proposal_sha256'][:12], 'skill': entry['skill'], 'verdict': entry['verdict'],
               'action': entry.get('action', entry['verdict']), 'gate': entry.get('gate'),
               'recorded_at': entry['recorded_at']}
              for entry in entries if entry['type'] == 'verdict' and instant(entry['recorded_at']) >= since]
    return {**section, 'status': 'ran' if entries else 'empty', 'open': open_, 'decided_since': recent}


# ------------------------------------------------------------------------------------------------------ proposer

def split_file(store, suite):
    """Where intake.py split records a suite's split."""
    suite = Path(suite).expanduser().resolve()
    return store / 'splits' / f"{suite.stem}-{hashlib.sha256(str(suite).encode()).hexdigest()[:8]}.json"


def proposer_argv(store, profile_arg, skill, suite, split, output, ledger):
    """The proposer's packing command. Kept in one place: propose.py's interface is still settling."""
    return [*script('propose.py'), '--store', store, *(['--profile', profile_arg] if profile_arg else []), 'pack',
            '--skill', skill, '--suite', suite, '--split', split, '--output', output, '--ledger', ledger]


def proposer_section(runner, args, store, ledger):
    section = {'title': 'Proposer packet'}
    if not args.proposer_packet:
        return {**section, 'status': 'off', 'why': 'not requested: --proposer-packet prepares one'}
    if not (SCRIPTS / 'propose.py').is_file():
        return {**section, 'status': 'unavailable', 'why': f'propose.py is not installed beside cycle.py '
                                                           f'({SCRIPTS}): proposer packet skipped'}
    split = split_file(store, args.proposer_suite)
    if not split.is_file():
        return {**section, 'status': 'skipped', 'why': f'no split recorded for {args.proposer_suite} (expected {split}): '
                                                       'run intake.py split first; the cycle never treats every case as train'}
    output = runner.cycle_dir / 'proposer'
    argv = proposer_argv(store, args.profile, args.proposer_skill, args.proposer_suite, split, output, ledger)
    result = runner.run('proposer', argv)
    status = 'planned' if result is None else 'ran' if result[0] == 0 else 'error'
    return {**section, 'status': status, 'command': shown(argv), 'output': str(output),
            **({'error': f'propose.py exited {result[0]}'} if status == 'error' else {}),
            'note': 'A packet for the proposer, not a proposal: nothing is registered or changed.'}


# ------------------------------------------------------------------------------------------------------ pile-up

def store_section(runner, store, ledger, warn_unevaluated, warn_mb):
    """store.py usage: where unevaluated tasks or bytes have piled up. Nothing expires and the cycle deletes nothing."""
    argv = [*script('store.py'), '--store', store, '--ledger', ledger, 'usage', '--json',
            '--warn-unevaluated', warn_unevaluated, '--warn-mb', f'{warn_mb:g}']
    result = runner.run('store', argv)
    section = {'title': 'Store pile-up', 'command': shown(argv),
               'note': 'Nothing in the store expires. Where a project has piled up, suggest an agent-eval review of its '
                       'unevaluated tasks to the owner; after it, `store.py cleanup` lists what the review no longer '
                       'needs, and deletes it only with --delete --expect <its digest> once the owner agrees to that list.'}
    if result is None:
        return {**section, 'status': 'planned', 'projects': []}
    code, out = result
    try:
        report = json.loads(out) if code == 0 else None
    except ValueError:
        report = None
    if not isinstance(report, dict) or not isinstance(report.get('projects'), list):
        return {**section, 'status': 'error', 'projects': [], 'error': f'store.py usage exited {code}'}
    projects = [{'id': p['id'], 'bytes': p['bytes'], 'tasks': len(p['tasks']), 'unevaluated': len(p['unevaluated']),
                 'removable_bytes': p['removable_bytes'], 'pile_up': p['pile_up'], 'reasons': p['reasons']}
                for p in report['projects']]
    return {**section, 'status': 'reminder' if report['piled_up'] else 'ok', 'bytes': report['bytes'],
            'thresholds': report['thresholds'], 'projects': projects, 'piled_up': report['piled_up'],
            **({'warning': report['warning']} if report.get('warning') else {})}


# --------------------------------------------------------------------------------------------------- the digest

def cycle_directory(store, now):
    root = store / 'cycles'
    base = root / now.date().isoformat()
    candidate, number = base, 2
    while candidate.exists():
        candidate, number = root / f'{base.name}-{number}', number + 1
    return candidate


def read_state(store):
    path = store / 'cycles' / STATE
    try:
        state = json.loads(path.read_text())
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def md_table(header, rows):
    clean = lambda value: str('-' if value is None else value).replace('|', '\\|').replace('\n', ' ')
    return '\n'.join(['| ' + ' | '.join(header) + ' |', '|' + '---|' * len(header),
                      *('| ' + ' | '.join(clean(cell) for cell in row) + ' |' for row in rows)])


def markdown(digest):
    s = digest['sections']
    lines = [f"# Weekly cycle, {digest['started_at'][:10]}" + (' (plan)' if digest['dry_run'] else ''), '',
             f"Store `{digest['store']}`, profile {digest['profile'] or 'none'}. Since {digest['since']} "
             f"({digest['since_basis']}). Agent launches: {digest['launches']['used']}"
             + (f" of a budget of {digest['launches']['max_runs']}" if digest['launches']['max_runs'] is not None else '')
             + '.', '',
             'Proposal-only: this cycle reviewed and judged nothing, changed no skill, suite or harness, registered '
             'nothing and sent nothing anywhere. Every decision below is the owner\'s.', '']

    def head(section):
        lines.extend([f"## {section['title']}", '', f"Status: {section['status']}"
                      + (f" ({section['why']})" if section.get('why') else '') + '.', ''])

    sessions = s['sessions']
    head(sessions)
    if sessions['sessions']:
        lines += [md_table(['Entry', 'Recorded', 'Host', 'Project', 'State', 'Path'],
                           [[r['id'], (r['recorded_at'] or '')[:19], r['host'], Path(r['project'] or '-').name, r['state'],
                             r['path']] for r in sessions['sessions']]), '',
                  'Pick a session where something went wrong that matters; review it (session.py), then draft a case '
                  'with `intake.py draft --entry <id>`.', '']
    elif sessions['status'] == 'ran':
        lines += ['No new unreviewed session.', '']
    lines += [sessions['note'], '', f"`{sessions['command']}`", '']
    if sessions.get('error'):
        lines += [f"Error: {sessions['error']}", '']

    rework = s['rework']
    head(rework)
    for item in rework['ran']:
        summary = item.get('summary') or {}
        lines.append(f"- {item['task']}: {item['status']}"
                     + (f"; {summary.get('reworked')} of {summary.get('targets')} target commit(s) reworked, "
                        f"{summary.get('window_complete')} window(s) complete; `{item['output']}`" if summary else '')
                     + (f"; {item['error']}" if item.get('error') else ''))
    for item in rework['not_due']:
        lines.append(f"- {item['task']}: merged {item['merged_at'][:10]}, due {item['due']}")
    for item in rework['refused']:
        lines.append(f"- {item['task']}: merge.json refused: {item['why']}")
    for item in rework['listed']:
        lines += [f"- {item['task']}: {item['why']}", '', '  ' + fence(item['command']).replace('\n', '\n  ')]
    if not (rework['ran'] or rework['not_due'] or rework['refused'] or rework['listed']):
        lines.append('No scored task awaits a rescore.')
    lines += ['', rework['note'], '']

    saturation = s['saturation']
    head(saturation)
    if saturation['status'] == 'ran':
        lines.append(f"Read {saturation['reports_read']} scored report(s); saturated active cases (every usable run "
                     f"passed, at least {saturation['minimum_runs']}): "
                     + (', '.join(f"{c['case']} ({c['runs']} runs)" for c in saturation['saturated']) or 'none') + '.')
        lines += ['', saturation['note']]
    elif saturation.get('error'):
        lines += [f"Error: {saturation['error']}", '', fence(saturation.get('output') or '(no output)')]
    if saturation.get('command'):
        lines += ['', f"`{saturation['command']}`"]
    lines.append('')

    judge = s['judge']
    head(judge)
    lines += [f'- {reminder}' for reminder in judge['reminders']] or [f"{len(judge['packets'])} probe report(s) read; "
                                                                      'none is stale or alarming.']
    lines.append('')

    triggers = s['triggers']
    head(triggers)
    if triggers.get('changed'):
        lines.append('Changed since the last cycle: ' + ', '.join(
            f"{c['skill']}{' (new)' if c['new'] else ''}" for c in triggers['changed'])
                     + f"; {triggers['unchanged']} unchanged.")
        screen = triggers.get('screen') or {}
        if screen.get('status') == 'ran':
            totals = screen['totals'] or {}
            lines.append(f"Cost screen: `{screen['markdown']}`. Always-on, changed skills only: Claude Code "
                         f"~{totals.get('claude-code', {}).get('tokens')} tokens, Codex "
                         f"~{totals.get('codex', {}).get('tokens')}, Copilot CLI "
                         f"~{totals.get('github-copilot', {}).get('tokens')}.")
            lines += [f'- {name}: {"; ".join(flags)}' for name, flags in screen['flags'].items()]
        elif screen:
            lines.append(f"Cost screen {screen['status']}" + (f": {screen['error']}" if screen.get('error') else '')
                         + f". `{screen['command']}`")
        for probe in triggers['probes']:
            lines.append(f"- Probe {probe['skill']}: {probe['status']}" + (f" ({probe['why']})" if probe.get('why') else '')
                         + (f"; {probe['launches']} launches" if probe.get('launches') else '')
                         + (f"; report `{probe['report']}`" if probe.get('report') else '')
                         + (f"; {probe['error']}" if probe.get('error') else ''))
            if probe.get('command') and probe['status'] != 'ran':
                lines += ['', '  ' + fence(probe['command']).replace('\n', '\n  ')]
    lines.append('')

    upstream = s['upstream']
    head(upstream)
    if upstream.get('basis'):
        lines += [f"Compared with {upstream['basis']}.", '']
    if upstream.get('markdown'):
        lines.append(upstream['markdown'])
    drafts = [c['draft_proposal'] for c in upstream.get('changes', []) if c.get('draft_proposal')]
    if drafts:
        lines += ['Draft proposals, unregistered: ' + ', '.join(f'`{d}`' for d in drafts), '']

    ledger = s['ledger']
    head(ledger)
    if ledger.get('error'):
        lines.append(f"Error: {ledger['error']}")
    else:
        lines.append('Open (registered, no verdict): ' + (', '.join(
            f"{o['proposal']} {o['skill']} {o['surface']} ({o['roles']})" for o in ledger['open']) or 'none') + '.')
        lines.append('Decided since the last cycle: ' + (', '.join(
            f"{d['proposal']} {d['skill']}: {d['verdict']} ({d['action']}), gate {d['gate'] or 'none'}"
            for d in ledger['decided_since']) or 'none') + '.')
    lines += ['', f"`{ledger['command']}`", '']

    proposer = s['proposer']
    head(proposer)
    if proposer.get('command'):
        lines += [f"`{proposer['command']}`", '']

    pile = s['store']
    head(pile)
    megabytes = lambda value: f'{value / 10 ** 6:.1f} MB'
    if pile['projects']:
        lines += [md_table(['Project', 'Size', 'Tasks', 'Unevaluated', 'Removable after review', 'Piled up'],
                           [[p['id'], megabytes(p['bytes']), p['tasks'], p['unevaluated'], megabytes(p['removable_bytes']),
                             '; '.join(p['reasons']) or 'no'] for p in pile['projects']]), '']
    elif pile['status'] in ('ok', 'reminder'):
        lines += ['The store holds no project.', '']
    for key in ('error', 'warning'):
        if pile.get(key):
            lines += [f"{key.capitalize()}: {pile[key]}", '']
    lines += [pile['note'], '', f"`{pile['command']}`", '']

    lines += ['## Commands', '', md_table(['Step', 'Ran', 'Exit', 'Launches', 'Command'],
                                          [[c['step'], 'yes' if c['ran'] else f"no: {c.get('why_not', '')}",
                                            c.get('returncode'), c['launches'], f"`{shown(c['argv'])}`"]
                                           for c in digest['commands']]), '']
    return '\n'.join(lines)


def weekly(args, execute=None, environ=None):
    """Run (or plan) one cycle. Returns the digest; writes it and the state unless this is a plan."""
    now = instant(args.now) if args.now else utc_now()
    evaluate = sibling('evaluate')
    profile = evaluate.load_profile(args.profile)
    store = Path(args.store or profile.get('store') or Path.home() / DEFAULT_STORE).expanduser().resolve()
    state = read_state(store)
    if args.since:
        since, basis = instant(args.since), 'given with --since'
    elif state.get('last_cycle_at'):
        since, basis = instant(state['last_cycle_at']), 'the last cycle'
    else:
        since, basis = now - datetime.timedelta(days=FIRST_WINDOW_DAYS), f'no earlier cycle: the last {FIRST_WINDOW_DAYS} days'
    runner = Runner(cycle_directory(store, now), args.dry_run, execute, environ)
    ledger = (args.ledger or store / evaluate.LEDGER_NAME)
    suite = args.suite or profile.get('suite')
    budget = {'max_runs': args.max_runs, 'used': 0}
    sections = {'sessions': sessions_section(runner, store, since),
                'rework': rework_section(runner, store, now, args.days),
                'saturation': saturation_section(runner, args.profile, suite, ledger),
                'judge': judge_section(store, now, args.judge_age_days, args.flip_rate)}
    sections['triggers'], digests = triggers_section(
        runner, args.skills, state.get('skills') or {}, query_files(args.probe_queries),
        {'run': args.run_probes, 'host': args.probe_host, 'runs': args.probe_runs, 'timeout': args.probe_timeout,
         'bin': args.probe_bin, 'pass_env': args.probe_pass_env, 'host_args': args.probe_host_arg}, budget)
    lock = args.lock.expanduser().resolve() if args.lock else None
    sections['upstream'], lock_snapshot = upstream_section(lock, state, since, runner, store)
    sections['ledger'] = ledger_section(ledger, since)
    sections['proposer'] = proposer_section(runner, args, store, ledger)
    sections['store'] = store_section(runner, store, ledger, args.warn_unevaluated, args.warn_mb)
    digest = {'schema_version': 1, 'kind': 'agent_eval_cycle', 'cycle': 'weekly', 'dry_run': args.dry_run,
              'started_at': now.isoformat(), 'store': str(store), 'profile': profile.get('name'),
              'since': since.isoformat(), 'since_basis': basis, 'cycle_dir': str(runner.cycle_dir),
              'launches': budget, 'sections': sections, 'commands': runner.commands}
    if args.dry_run:
        return digest
    digest['finished_at'] = utc_now().isoformat()
    private_write(runner.cycle_dir / 'digest.json', json.dumps(digest, indent=2) + '\n')
    private_write(runner.cycle_dir / 'digest.md', markdown(digest))
    skills = {**(state.get('skills') or {}), **digests}
    private_write(store / 'cycles' / STATE, json.dumps(
        {'schema_version': 1, 'last_cycle_at': now.isoformat(), 'last_digest': str(runner.cycle_dir / 'digest.md'),
         'skills': skills, 'lock': lock_snapshot or state.get('lock')}, indent=2) + '\n')
    return digest


# -------------------------------------------------------------------------------------------------- schedule

def pinned(args):
    """The profile and store resolved now, from here: a scheduler starts the cycle in another directory."""
    profile = sibling('evaluate').load_profile(args.profile)
    store = Path(args.store or profile.get('store') or Path.home() / DEFAULT_STORE).expanduser().resolve()
    return ('none' if args.profile == 'none' else str(profile['path']) if profile else None), store


def schedule_command(args, weekly_args):
    profile, store = pinned(args)
    return [python(), '-B', str(SCRIPTS / 'cycle.py'), *(['--profile', profile] if profile else []),
            '--store', str(store), 'weekly', *weekly_args]


def check_absolute(parsed):
    paths = [parsed.suite, parsed.ledger, parsed.lock, parsed.proposer_skill, parsed.proposer_suite, *parsed.skills,
             *(Path(value.partition('=')[2]) for value in parsed.probe_queries)]
    relative = [str(path) for path in paths if path is not None and not Path(path).expanduser().is_absolute()]
    if relative:
        raise ValueError('A schedule runs from another directory: give absolute paths, not ' + ', '.join(relative))


def print_schedule(args, weekly_args, parser):
    parsed = parser.parse_args(['weekly', *weekly_args])
    check_absolute(parsed)
    validate_weekly(parsed)
    if parsed.dry_run:
        raise ValueError('A scheduled cycle that only plans writes no digest; leave out --dry-run')
    command = schedule_command(args, weekly_args)
    log = Path(args.log).expanduser().resolve() if args.log else pinned(args)[1] / 'cycles' / 'schedule.log'
    day, hour, minute = args.weekday, args.hour, args.minute
    if args.kind == 'cron':
        line = shown(command) + f' >> {shlex.quote(str(log))} 2>&1'
        line = line.replace('%', '\\%')  # cron reads an unescaped % as a newline
        return (f'# agent-eval weekly cycle, {WEEKDAYS[day]} {hour:02d}:{minute:02d} local time. Add with `crontab -e`.\n'
                '# Printed only: nothing was installed. The machine must be awake at that minute; cron does not\n'
                f'# catch up a missed run. Create {log.parent} first: the shell opens the log before the cycle runs.\n'
                f'{minute} {hour} * * {day} {line}\n')
    if args.kind == 'launchd':
        escape = lambda text: text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
        arguments = '\n'.join(f'    <string>{escape(part)}</string>' for part in command)
        output = (f'  <key>StandardOutPath</key>\n  <string>{escape(str(log))}</string>\n'
                  f'  <key>StandardErrorPath</key>\n  <string>{escape(str(log))}</string>\n')
        return ('<?xml version="1.0" encoding="UTF-8"?>\n'
                '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
                f'<!-- agent-eval weekly cycle. Printed only: nothing was installed. Save as\n'
                f'     ~/Library/LaunchAgents/{LABEL}.plist; the per-user launchd loads it at the next login.\n'
                f'     Create {escape(str(log.parent))} first, for the log. -->\n'
                '<plist version="1.0">\n<dict>\n'
                f'  <key>Label</key>\n  <string>{LABEL}</string>\n'
                f'  <key>ProgramArguments</key>\n  <array>\n{arguments}\n  </array>\n'
                '  <key>StartCalendarInterval</key>\n  <dict>\n'
                f'    <key>Weekday</key>\n    <integer>{day}</integer>\n'
                f'    <key>Hour</key>\n    <integer>{hour}</integer>\n'
                f'    <key>Minute</key>\n    <integer>{minute}</integer>\n  </dict>\n'
                f'{output}</dict>\n</plist>\n')
    def unit_word(part):  # systemd expands % specifiers and $ variables in ExecStart
        part = part.replace('%', '%%').replace('$', '$$')
        if re.search(r'[\s"\'\\]', part):
            part = '"' + part.replace('\\', '\\\\').replace('"', '\\"') + '"'
        return part
    exec_line = ' '.join(unit_word(part) for part in command)
    output = f'StandardOutput=append:{log}\nStandardError=append:{log}\n'
    return (f'# agent-eval weekly cycle. Printed only: nothing was installed.\n'
            f'# Save the two units below as ~/.config/systemd/user/{UNIT}.service and {UNIT}.timer, then run\n'
            f'#   systemctl --user daemon-reload && systemctl --user enable --now {UNIT}.timer\n'
            '# A user timer runs only while your user manager runs; `loginctl enable-linger` keeps it after logout.\n'
            f'# Create {log.parent} first, for the log.\n'
            f'# --- {UNIT}.service\n'
            '[Unit]\nDescription=agent-eval weekly cycle (proposal-only)\n\n'
            f'[Service]\nType=oneshot\nExecStart={exec_line}\n{output}\n'
            f'# --- {UNIT}.timer\n'
            '[Unit]\nDescription=Run the agent-eval weekly cycle\n\n'
            f'[Timer]\nOnCalendar={WEEKDAYS[day]} *-*-* {hour:02d}:{minute:02d}:00\nPersistent=true\n\n'
            '[Install]\nWantedBy=timers.target\n')


# ----------------------------------------------------------------------------------------------------- command line

def validate_weekly(args):
    if args.days <= 0:
        raise ValueError('--days is a positive number')
    if args.run_probes and (args.max_runs is None or not args.probe_host):
        raise ValueError('--run-probes launches agents: give --probe-host and a --max-runs budget')
    if args.max_runs is not None and args.max_runs < 1:
        raise ValueError('--max-runs is a positive whole number')
    if args.probe_runs < 1:
        raise ValueError('--probe-runs is a positive whole number')
    if args.warn_unevaluated < 1 or args.warn_mb <= 0:
        raise ValueError('--warn-unevaluated and --warn-mb take positive numbers')
    if args.proposer_packet and not (args.proposer_skill and args.proposer_suite):
        raise ValueError('--proposer-packet needs --proposer-skill DIR and --proposer-suite PATH')
    query_files(args.probe_queries)
    for root in args.skills:
        if not root.expanduser().is_dir():
            raise ValueError(f'--skills {root} is not a directory')
    if args.lock is not None and not args.lock.expanduser().is_file():
        raise ValueError(f'--lock {args.lock} is not a file')


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--profile', help="Bundle or project specifics: a path, a sibling skill's name, or 'none'")
    parser.add_argument('--store', type=Path, help="Defaults to the profile's store, else ~/.agent/agent-eval")
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('weekly', 'plan'):
        cycle = commands.add_parser(name, help='Run one weekly cycle' if name == 'weekly' else
                                    'Print what weekly would do; run and write nothing')
        cycle.add_argument('--dry-run', action='store_true', help='The same as plan')
        cycle.add_argument('--since', help='ISO date or time; default the last cycle, else the last 7 days')
        cycle.add_argument('--now', help=argparse.SUPPRESS)
        cycle.add_argument('--days', type=float, default=DAYS, help='Rework window after a merge (default 14)')
        cycle.add_argument('--suite', type=Path, help="Suite to read for saturation; default the profile's")
        cycle.add_argument('--ledger', type=Path, help='Experiment ledger; default <store>/ledger.jsonl')
        cycle.add_argument('--judge-age-days', type=float, default=JUDGE_AGE_DAYS,
                           help='Remind when the newest judge probes are older (default 30)')
        cycle.add_argument('--flip-rate', type=float, default=FLIP_RATE,
                           help='Remind when a recent packet\'s judge flip rate is above this (default 0.2)')
        cycle.add_argument('--skills', type=Path, action='append', default=[],
                           help='A skill directory or a folder of them to watch for changes; repeat')
        cycle.add_argument('--probe-queries', action='append', default=[], metavar='NAME=PATH',
                           help='The trigger query file for a skill, kept outside every skill; repeat')
        cycle.add_argument('--run-probes', action='store_true',
                           help='Run the trigger probes of changed skills: launches agents; needs --max-runs')
        cycle.add_argument('--max-runs', type=int, help='Most agent launches this cycle may make')
        cycle.add_argument('--probe-host', choices=('claude-code', 'codex', 'github-copilot'))
        cycle.add_argument('--probe-runs', type=int, default=3, help='Runs per query (default 3)')
        cycle.add_argument('--probe-timeout', type=float, help='Seconds per probe run')
        cycle.add_argument('--probe-bin', help='Host CLI executable for probes')
        cycle.add_argument('--probe-pass-env', action='append', default=[], metavar='NAME',
                           help='A variable the probe passes to the host; repeat')
        cycle.add_argument('--probe-host-arg', action='append', default=[], metavar='ARG',
                           help='An argument for the host CLI, passed after --; repeat, as --probe-host-arg=--flag')
        cycle.add_argument('--lock', type=Path, help='An upstream lock (sources/commit/skills) to compare with the last cycle')
        cycle.add_argument('--proposer-packet', action='store_true', help='Prepare a proposer packet (propose.py pack)')
        cycle.add_argument('--proposer-skill', type=Path, help='The skill the proposer packet is for')
        cycle.add_argument('--proposer-suite', type=Path, help='The suite whose recorded split the packet uses')
        cycle.add_argument('--warn-unevaluated', type=int, default=sibling('store').WARN_UNEVALUATED, metavar='N',
                           help='Store pile-up: a project with N or more unevaluated tasks (default 10)')
        cycle.add_argument('--warn-mb', type=float, default=sibling('store').WARN_MB, metavar='MB',
                           help='Store pile-up: a project above MB megabytes (default 500)')
    schedule = commands.add_parser('print-schedule', help='Print a schedule entry that runs weekly; installs nothing. '
                                                          'Arguments for weekly go after --')
    schedule.add_argument('--kind', choices=KINDS, required=True)
    schedule.add_argument('--weekday', type=int, default=1, choices=range(7), help='0 Sunday to 6 Saturday; default 1')
    schedule.add_argument('--hour', type=int, default=7, choices=range(24), help='Local hour (default 7)')
    schedule.add_argument('--minute', type=int, default=17, choices=range(60), help='Minute (default 17, off the hour)')
    schedule.add_argument('--log', type=Path, help="Append the cycle's output here; default <store>/cycles/schedule.log")
    return parser


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    extra = argv[argv.index('--') + 1:] if '--' in argv else []
    argv = argv[:argv.index('--')] if '--' in argv else argv
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == 'print-schedule':
            sys.stdout.write(print_schedule(args, extra, parser))
            return 0
        if extra:
            raise ValueError('Only print-schedule takes arguments after --; use --probe-host-arg for the host CLI')
        args.dry_run = args.dry_run or args.command == 'plan'
        validate_weekly(args)
        digest = weekly(args)
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.exit(2, f'{error}\n')
    if digest['dry_run']:
        sys.stdout.write(markdown(digest))
    else:
        print(Path(digest['cycle_dir']) / 'digest.md')
    return 0


if __name__ == '__main__':
    sys.exit(main())
