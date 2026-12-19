#!/usr/bin/env python3
"""Case intake: index the sessions a host's own hook reports, draft an eval case from a reviewed session, and split a
suite's active cases into train and held-out.

No agent or model calls, and nothing is sent anywhere. `record` runs inside a host's hook: it reads the hook's JSON
payload on stdin, appends one line of metadata (never transcript content) to <store>/sessions.jsonl, prints nothing
and always exits 0, writing any failure to <store>/intake-errors.log. It never looks for sessions on disk: it records
only the session the payload names.
"""
import argparse
import datetime
import difflib
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
INDEX, ERRORS, LOCK = 'sessions.jsonl', 'intake-errors.log', 'sessions.lock'
DEFAULT_STORE = '.agent/agent-eval'  # under the home directory, as in evaluate.py
HOSTS = ('claude-code', 'codex', 'github-copilot')
FORMAT = {'claude-code': 'claude', 'codex': 'rollout', 'github-copilot': 'copilot'}
# The hook events intake records, by the names hosts put in a payload or a configuration, and what each means here.
EVENTS = {'SessionEnd': 'session_end', 'sessionEnd': 'session_end', 'Stop': 'turn_end', 'agentStop': 'turn_end'}
# What each host's hook configuration runs at session end, from its own documentation: see references/intake.md.
INSTALL = {'claude-code': 'SessionEnd', 'codex': 'SessionEnd', 'github-copilot': 'agentStop'}
# The event names each host's own configuration takes for them. Copilot also accepts Claude Code's, with other fields.
HOST_EVENTS = {'claude-code': ('SessionEnd', 'Stop'), 'codex': ('SessionEnd', 'Stop'),
               'github-copilot': ('agentStop', 'sessionEnd')}
PAYLOAD_LIMIT = 16 << 20
# Codex puts harness context in the user role; a draft's prompt skips these, as session.py skips Claude Code's.
INJECTED_PREFIXES = ('# AGENTS.md instructions', '<environment_context>', '<user_instructions>', '<user_shell_command>',
                     '<turn_aborted>', '<permissions instructions>', '<skills_instructions>', '<INSTRUCTIONS>')
WHOLE_TAG = re.compile(r'\s*<([A-Za-z_][\w-]*)>.*</\1>\s*\Z', re.S)
CASE_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}')


def now():
    return datetime.datetime.now(datetime.timezone.utc)


def private_append(path, text):
    """Append to a file only its owner can read; the store holds paths to private transcripts."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(descriptor, 'a') as stream:
        stream.write(text)


def default_store():
    return Path.home() / DEFAULT_STORE


def resolve_store(store=None, profile=None, project=None):
    """The store as the other scripts resolve it: --store, else the profile's, else ~/.agent/agent-eval."""
    if store:
        return Path(store).expanduser().resolve()
    from evaluate import load_profile
    return Path(load_profile(profile, project).get('store') or default_store()).expanduser().resolve()


def digest(path):
    """SHA-256 and size of a file's bytes as read now, one block at a time; the content is not kept."""
    sha, size = hashlib.sha256(), 0
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            sha.update(block)
            size += len(block)
    return sha.hexdigest(), size


def entry_id(host, session_id):
    return hashlib.sha256(f'{host}\0{session_id}'.encode()).hexdigest()[:12]


def text(payload, *names):
    for name in names:
        value = payload.get(name)
        if isinstance(value, str) and value.strip():
            return value
    return None


def host_of(path, environ, hint):
    """Which host wrote a record: from its saved location first, then from the hook's environment, then as declared."""
    if path is not None:
        if re.fullmatch(r'rollout-.+\.jsonl(\.zst)?', path.name):
            return 'codex'
        if path.name == 'events.jsonl' and path.parent.parent.name == 'session-state':
            return 'github-copilot'
        if path.suffix == '.jsonl' and path.parent.parent.name == 'projects':
            return 'claude-code'
    # Copilot CLI runs hooks from a project's .claude/settings.json too, and gives every hook these variables.
    if any(name in environ for name in ('COPILOT_CLI', 'COPILOT_HOOK_DIR', 'COPILOT_PROJECT_DIR')):
        return 'github-copilot'
    return hint


def index_entry(payload, hint=None, event_hint=None, environ=None, at=None):
    """One index line from a hook payload. Raises ValueError when the payload does not name a session record."""
    environ = os.environ if environ is None else environ
    if not isinstance(payload, dict):
        raise ValueError('the hook payload is not a JSON object')
    raw_event = text(payload, 'hook_event_name') or event_hint
    if raw_event is None:  # Copilot CLI's camelCase payloads carry no event name
        raw_event = 'agentStop' if 'stopReason' in payload else 'sessionEnd' if 'reason' in payload else None
    if raw_event not in EVENTS:
        raise ValueError(f'not an end-of-session or end-of-turn event: {raw_event}')
    session_id = text(payload, 'session_id', 'sessionId')
    if session_id is None:
        raise ValueError('the payload names no session id')
    named = text(payload, 'transcript_path', 'transcriptPath')
    path = Path(named).expanduser() if named else None
    host = host_of(path, environ, hint)
    source = 'payload'
    if path is None and host == 'github-copilot' and re.fullmatch(r'[A-Za-z0-9._-]+', session_id):
        # Copilot's sessionEnd payload has no transcript path; its event log sits at a documented place named by the id.
        home = Path(environ.get('COPILOT_HOME') or Path(environ.get('HOME') or Path.home()) / '.copilot').expanduser()
        path, source = home / 'session-state' / session_id / 'events.jsonl', 'derived'
    if path is None:
        raise ValueError(f'the payload for session {session_id} names no transcript path')
    if host not in HOSTS:
        raise ValueError(f'cannot tell which host wrote {path}; pass --host')
    path = path.resolve()
    # Copilot CLI 1.0.125 in prompt mode was seen writing its event log only after its end hooks ran: index the place
    # the host named even when nothing is there yet, and say so.
    sha256, size = digest(path) if path.is_file() else (None, None)
    cwd = text(payload, 'cwd') or environ.get('COPILOT_PROJECT_DIR') or environ.get('CLAUDE_PROJECT_DIR') or os.getcwd()
    from session import project_identity, project_key
    project = project_identity(Path(cwd))
    entry = {'schema_version': 1, 'id': entry_id(host, session_id), 'recorded_at': (at or now()).isoformat(),
             'host': host, 'format': FORMAT[host], 'session_id': session_id, 'path': str(path), 'path_source': source,
             'cwd': cwd, 'project': str(project), 'project_id': project_key(project),
             'event': EVENTS[raw_event], 'host_event': raw_event, 'present': size is not None, 'size': size,
             'sha256': sha256}
    if path.suffix == '.zst':
        entry['compressed'] = True
    if EVENTS[raw_event] == 'session_end' and text(payload, 'reason'):
        entry['reason'] = payload['reason']
    if hint and hint != host:
        entry['registered_as'] = hint  # a hook written for one host that another ran, e.g. Copilot reading .claude/
    return entry


def read_index(store):
    """Every well-formed line of the index, and how many lines could not be read."""
    path, entries, bad = store / INDEX, [], 0
    if not path.exists():
        return entries, bad
    for line in path.read_text().splitlines():
        try:
            entry = json.loads(line)
            if not isinstance(entry, dict) or not {'id', 'session_id', 'host', 'path', 'recorded_at'} <= set(entry):
                raise ValueError
            entries.append(entry)
        except ValueError:
            bad += 1
    return entries, bad


def append_entry(store, entry):
    """Add the line unless the same session, event and bytes are already indexed. Returns whether it was added."""
    store.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock = os.open(store / LOCK, os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        try:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        except ImportError:  # no advisory lock on this platform; concurrent hooks may then both append
            pass
        key = ('host', 'session_id', 'event', 'sha256')
        if any(all(old.get(name) == entry[name] for name in key) for old in read_index(store)[0]):
            return False
        private_append(store / INDEX, json.dumps(entry) + '\n')
        return True
    finally:
        os.close(lock)


def log_error(store, message):
    try:
        private_append(Path(store) / ERRORS, f'{now().isoformat()} record: {message}\n')
    except OSError:
        pass


class Refusal(Exception):
    pass


class QuietParser(argparse.ArgumentParser):
    """An argument parser that raises instead of printing and exiting: a hook must stay silent."""
    def error(self, message):
        raise Refusal(message)


def record(argv, stdin=None, environ=None):
    """The hook entry point: never raises, never prints, always returns 0."""
    # Where to log, read before anything can fail: a mistake later in the command still lands in the named store.
    named = [value.split('=', 1)[1] if value.startswith('--store=') else argv[index + 1] if index + 1 < len(argv) else ''
             for index, value in enumerate(argv) if value == '--store' or value.startswith('--store=')]
    store = Path(named[-1]).expanduser() if named and named[-1] else None
    try:
        parser = QuietParser(prog='intake.py record', add_help=False)
        parser.add_argument('--host', choices=HOSTS)
        parser.add_argument('--event', choices=sorted(EVENTS))
        parser.add_argument('--store')
        parser.add_argument('--profile')
        args = parser.parse_args(argv)
        raw = (stdin or sys.stdin.buffer).read(PAYLOAD_LIMIT + 1)
        if len(raw) > PAYLOAD_LIMIT:
            raise Refusal('the hook payload is larger than 16 MiB')
        payload = json.loads(raw)
        cwd = payload.get('cwd') if isinstance(payload, dict) and isinstance(payload.get('cwd'), str) else None
        store = resolve_store(args.store, args.profile, Path(cwd) if cwd and Path(cwd).is_dir() else None)
        append_entry(store, index_entry(payload, args.host, args.event, environ))
    except BaseException as error:  # noqa: BLE001 - a hook must not fail its host, whatever went wrong
        if isinstance(error, KeyboardInterrupt):
            return 0
        log_error(store or default_store(), f'{type(error).__name__}: {error}')
    return 0


# ---------------------------------------------------------------------------------------------------- list

def sessions(entries):
    """One row per indexed session, from its latest line."""
    rows = {}
    for entry in entries:
        row = rows.setdefault(entry['id'], {'events': set(), 'lines': 0, 'first_recorded_at': entry['recorded_at']})
        row['events'].add(entry.get('event'))
        row['lines'] += 1
        if 'latest' not in row or entry['recorded_at'] >= row['latest']['recorded_at']:
            row['latest'] = entry
    return [{**row['latest'], 'events': sorted(e for e in row['events'] if e), 'lines': row['lines'],
             'first_recorded_at': row['first_recorded_at']} for row in rows.values()]


def reviewed(store):
    """Session paths a review in the store extracted (its observation's provenance) or a draft cites (its origin)."""
    found = set()
    for observation in store.glob('*/*/*/observation.json'):
        try:
            provenance = json.loads(observation.read_text()).get('provenance', '')
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(provenance, str) and provenance.startswith('session-review:'):
            found.update(provenance[len('session-review:'):].split(','))
    for draft in store.glob('*/cases/*.json'):
        try:
            found.update(case['origin']['path'] for case in json.loads(draft.read_text())['scenarios']
                         if isinstance(case.get('origin'), dict) and isinstance(case['origin'].get('path'), str))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return found


def day(value, end=False):
    try:
        at = datetime.datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        raise ValueError(f'not an ISO 8601 date or time: {value}') from None
    if len(value) == 10 and end:
        at += datetime.timedelta(days=1) - datetime.timedelta(microseconds=1)
    return at if at.tzinfo else at.replace(tzinfo=datetime.timezone.utc)


def listing(store, project=None, host=None, since=None, until=None, unreviewed=False):
    entries, bad = read_index(store)
    rows, done = sessions(entries), reviewed(store)
    if project is not None:
        from session import project_identity
        wanted = str(project_identity(Path(project)))
        rows = [row for row in rows if row.get('project') == wanted or row.get('project_id') == str(project)]
    if host:
        rows = [row for row in rows if row['host'] == host]
    if since:
        rows = [row for row in rows if day(row['recorded_at']) >= day(since)]
    if until:
        rows = [row for row in rows if day(row['recorded_at']) <= day(until, end=True)]
    for row in rows:
        row['reviewed'] = row['path'] in done
        try:
            size = Path(row['path']).stat().st_size
            row['state'] = 'unchanged' if size == row.get('size') else 'changed' if row.get('size') is not None \
                else 'written after the hook'
        except OSError:
            row['state'] = 'missing'
    if unreviewed:
        rows = [row for row in rows if not row['reviewed']]
    return sorted(rows, key=lambda row: row['recorded_at'], reverse=True), bad


def table(rows):
    lines = []
    for row in rows:
        size = '-' if row.get('size') is None else row['size']
        lines.append(f"{row['id']}  {row['recorded_at'][:19]}  {row['host']:<14}  {Path(row['project']).name:<20}  "
                     f"{'+'.join(row['events']):<20}  {size:>9}  {'reviewed' if row['reviewed'] else 'unreviewed':<10}  "
                     f"{row['state']:<9}  {row['path']}")
    return lines


# --------------------------------------------------------------------------------------------------- draft

def start_state(path, format, limit=400):
    """Where the session started, as far as its own records say: working directory, branch, commit, repository."""
    found = {}

    def keep(**values):
        for key, value in values.items():
            if isinstance(value, str) and value and key not in found:
                found[key] = value
    if format == 'exec':
        return found
    with path.open() as stream:
        for number, line in enumerate(stream):
            if number >= limit:
                break
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict):
                continue
            if format == 'claude':
                keep(cwd=row.get('cwd'), git_branch=row.get('gitBranch'), cli_version=row.get('version'))
            elif format == 'rollout' and row.get('type') == 'session_meta' and isinstance(row.get('payload'), dict):
                payload = row['payload']
                git = payload.get('git') if isinstance(payload.get('git'), dict) else {}
                keep(cwd=payload.get('cwd'), commit=git.get('commit_hash'), git_branch=git.get('branch'),
                     repository=git.get('repository_url'), cli_version=payload.get('cli_version'))
            elif format == 'copilot' and isinstance(row.get('data'), dict):
                data = row['data']
                context = data.get('context') if row.get('type') == 'session.start' else data \
                    if row.get('type') == 'session.context_changed' else None
                if isinstance(context, dict):
                    keep(cwd=context.get('cwd'), git_root=context.get('gitRoot'), git_branch=context.get('branch'),
                         commit=context.get('headCommit'), repository=context.get('repository'))
                if row.get('type') == 'session.start':
                    keep(cli_version=data.get('copilotVersion'))
    return found


def first_prompt(events):
    """The first message a person typed, with its evidence reference; harness context in the user role is skipped."""
    for event in events:
        if event.get('kind') != 'message' or event.get('role') != 'user' or event.get('sidechain') \
                or 'source' in event or event.get('phase') == 'queued':
            continue
        text = event.get('text') or ''
        if not text.strip() or text.lstrip().startswith(INJECTED_PREFIXES) or WHOLE_TAG.match(text):
            continue
        return text, event.get('evidence')
    return '', None


def review_reference(path):
    """A review the case came from: the file itself, or a review run directory's review.md, else its evidence.json."""
    path = Path(path).expanduser().resolve()
    if path.is_dir():
        path = next((path / name for name in ('review.md', 'evidence.json') if (path / name).is_file()), None)
        if path is None:
            raise ValueError('the review directory holds neither review.md nor evidence.json')
    return {'path': str(path), 'sha256': digest(path)[0]}


def archive_fixture(repository, commit, target):
    """Materialise a commit's tree with `git archive`: no checkout, no hooks, the working copy untouched."""
    repository = Path(repository).expanduser().resolve()

    def git(*args):
        result = subprocess.run(['git', '-C', str(repository), *args], capture_output=True, text=True)
        if result.returncode != 0:
            raise ValueError(f'git {" ".join(args)} failed in {repository}: {result.stderr.strip()}')
        return result.stdout.strip()
    full = git('rev-parse', '--verify', '--quiet', f'{commit}^{{commit}}')
    tree = git('rev-parse', f'{full}^{{tree}}')
    target.mkdir(parents=True, mode=0o700)
    process = subprocess.Popen(['git', '-C', str(repository), 'archive', '--format=tar', full],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        with tarfile.open(fileobj=process.stdout, mode='r|') as archive:
            if hasattr(tarfile, 'data_filter'):
                archive.extractall(target, filter='data')
            else:  # Python before 3.12: refuse anything that leaves the target or is not a plain file or directory
                for member in archive:
                    destination = (target / member.name).resolve()
                    if not destination.is_relative_to(target.resolve()) or not (member.isfile() or member.isdir()):
                        raise ValueError(f'refusing archive member {member.name}')
                    archive.extract(member, target)
    finally:
        process.stdout.close()
        error = process.stderr.read().decode()
        status = process.wait()
    if status != 0:
        raise ValueError(f'git archive failed: {error.strip()}')
    return {'repository': str(repository), 'commit': full, 'tree': tree, 'method': 'git archive'}


def draft(store, session=None, format=None, entry=None, case_id=None, review=None, output=None,
          fixture_repository=None, commit=None):
    """Write a draft case from one session. Returns (path, draft). Criteria are never written for the owner."""
    from evaluate import suite_files
    from session import FORMATS, extract, project_key
    indexed = None
    if entry:
        matches = {row['id']: row for row in sessions(read_index(store)[0]) if row['id'].startswith(entry)}
        if len(matches) != 1:
            raise ValueError(f'{"No" if not matches else "More than one"} indexed session matches {entry}')
        indexed = next(iter(matches.values()))
        session, format = Path(indexed['path']), indexed['format']
    if session is None or format not in FORMATS:
        raise ValueError('Name a session: --entry ID from the index, or --session PATH with --format')
    session = Path(session).expanduser().resolve()
    source = extract(session, format)
    prompt, where = first_prompt(source['events'])
    start = start_state(session, format)
    meta = next((e for e in source['events'] if e['kind'] in {'session_meta', 'thread.started'}), {})
    session_id = (indexed or {}).get('session_id') or meta.get('id') or meta.get('session_id') or meta.get('thread_id')
    host = (indexed or {}).get('host') or {'claude': 'claude-code', 'copilot': 'github-copilot'}.get(format, 'codex')
    short = {'claude-code': 'claude', 'codex': 'codex', 'github-copilot': 'copilot'}[host]
    case_id = case_id or f"{short}-{re.sub(r'[^A-Za-z0-9]', '', session_id or source['sha256'])[:8]}"
    if not CASE_ID.fullmatch(case_id):
        raise ValueError('A case id is 1-64 letters, digits, dots, hyphens or underscores')
    origin = {'host': host, 'format': format, **({'session_id': session_id} if session_id else {}),
              'path': str(session), 'sha256': source['sha256'], 'size': session.stat().st_size,
              'drafted_at': now().isoformat(), 'prompt_evidence': where, 'start': start}
    if indexed:
        origin['index_entry'] = indexed['id']
        if indexed.get('sha256') != source['sha256']:
            origin['indexed_sha256'] = indexed.get('sha256')
    if review:
        origin['review'] = review_reference(review)
    project = (indexed or {}).get('project') or start.get('git_root') or start.get('cwd')
    if output:
        path = Path(output).expanduser().resolve()
    else:
        path = store / (project_key(Path(project)) if project else 'unknown-project') / 'cases' / f'{case_id}.json'
    if path.exists():
        raise ValueError(f'Refusing to overwrite {path}')
    warnings = ['The prompt is the first message typed in the session, verbatim. Read it and trim it to the task: '
                'remove secrets, private paths and anything that states the expected outcome.']
    if not prompt:
        warnings.append('No typed prompt was found in this record (a `codex exec --json` stream need not repeat it). '
                        'Write the prompt from the request the session served.')
    if origin.get('indexed_sha256'):
        warnings.append('The session record changed after it was indexed: it grew, or was rewritten. The origin hash is '
                        'of the bytes read for this draft.')
    if 'commit' not in start:
        warnings.append(f'The {format} record names no starting commit; supply one with --commit when you add a fixture.')
    scenario = {'id': case_id, 'prompt': prompt, 'status': 'candidate', 'origin': origin, 'outcome_criteria': []}
    document = {'schema_version': 1,
                'draft': {'warnings': warnings, 'next': [
                    'Write outcome_criteria before reading how the session ended, its later commits or any review of '
                    "its outcome: take them from the requester's own words and the task's first done criteria. "
                    'Criteria written after seeing results inherit the agent\'s own targets.',
                    'Give the case a fixture (its starting repository) and a check for every criterion a command can decide.',
                    'Set status to active once it has criteria, a fixture and checks, then mark its split with intake.py split.',
                    'Keep the case out of anything an agent under test can read, and out of public repositories.']},
                'scenarios': [scenario]}
    fixture_dir = None
    try:
        if fixture_repository:
            commit = commit or start.get('commit')
            if not commit:
                raise ValueError('Name the starting commit with --commit: this session record names none')
            fixture_dir = path.parent / 'fixtures' / case_id
            if fixture_dir.exists():
                raise ValueError(f'Refusing to overwrite the fixture {fixture_dir}')
            origin['fixture'] = archive_fixture(fixture_repository, commit, fixture_dir)
            scenario['fixture'] = os.path.relpath(fixture_dir, path.parent)
            suite_files(document, path)  # refuses a fixture an agent could read its rubric in
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as stream:
            stream.write(json.dumps(document, indent=2) + '\n')
    except BaseException:
        if fixture_dir is not None and fixture_dir.exists():
            shutil.rmtree(fixture_dir)
        raise
    return path, document


# --------------------------------------------------------------------------------------------------- split

def rank(seed, case_id):
    return hashlib.sha256(f'{seed}\0{case_id}'.encode()).hexdigest()


def assign(suite, seed=0, fraction=0.3, stratify='category'):
    """A stable split of the active cases: a split a case already declares is kept; each stratum's unassigned cases
    fill its held-out share in a seeded hash order. Returns {case id: split}, the cases kept as declared, and the
    strata."""
    if not 0 < fraction < 1:
        raise ValueError('The held-out fraction is between 0 and 1')
    active = [case for case in suite['scenarios'] if case.get('status') == 'active']
    if not active:
        raise ValueError('No active cases to split: a case is split once its status is active')
    strata = {}
    for case in active:
        value = case.get(stratify, 'task' if stratify == 'category' else None)
        strata.setdefault(value if isinstance(value, str) else json.dumps(value, sort_keys=True), []).append(case)
    result, kept = {}, []
    for cases in strata.values():
        declared = [case for case in cases if case.get('split') in {'train', 'held-out'}]
        kept += [case['id'] for case in declared]
        result.update({case['id']: case['split'] for case in declared})
        target = int(fraction * len(cases) + 0.5)
        need = max(0, target - sum(case.get('split') == 'held-out' for case in declared))
        open_cases = sorted((case for case in cases if case not in declared), key=lambda case: rank(seed, case['id']))
        result.update({case['id']: 'held-out' if index < need else 'train' for index, case in enumerate(open_cases)})
    return result, kept, {name: [case['id'] for case in cases] for name, cases in strata.items()}


def split(suite_path, store, seed=0, fraction=0.3, stratify='category', write=False, allow_public=False, routes=None):
    from evaluate import held_out_exposure, load, validate_suite
    suite_path = Path(suite_path).expanduser().resolve()
    suite = load(suite_path)
    validate_suite(suite, routes)
    result, kept, strata = assign(suite, seed, fraction, stratify)
    marked = {**suite, 'scenarios': [{**case, 'split': result[case['id']]} if case['id'] in result else case
                                     for case in suite['scenarios']]}
    exposure = held_out_exposure(marked, suite_path)
    if write and exposure and not allow_public:
        raise ValueError(f'Refusing to write: {exposure}')
    if write and suite_path.suffix != '.json':
        raise ValueError('--write rewrites JSON suites only; mark the split by hand in a YAML suite')
    result_record = {'schema_version': 1, 'suite': str(suite_path),
              'suite_sha256': hashlib.sha256(suite_path.read_bytes()).hexdigest(), 'seed': seed, 'fraction': fraction,
              'stratify': stratify, 'created_at': now().isoformat(),
              'held_out': sorted(i for i, s in result.items() if s == 'held-out'),
              'train': sorted(i for i, s in result.items() if s == 'train'), 'kept_as_declared': sorted(kept),
              'strata': strata}
    target = store / 'splits' / f"{suite_path.stem}-{hashlib.sha256(str(suite_path).encode()).hexdigest()[:8]}.json"
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    target.write_text(json.dumps(result_record, indent=2) + '\n')
    os.chmod(target, 0o600)
    if write:
        suite_path.write_text(json.dumps(marked, indent=2) + '\n')
    return result_record, target, exposure


# ---------------------------------------------------------------------------------------------- install-hook

def hook_file(host, scope, project=None, environ=None):
    environ = os.environ if environ is None else environ
    home = Path(environ.get('HOME') or Path.home())
    if scope == 'user':
        return {'claude-code': Path(environ.get('CLAUDE_CONFIG_DIR') or home / '.claude') / 'settings.json',
                'codex': Path(environ.get('CODEX_HOME') or home / '.codex') / 'hooks.json',
                'github-copilot': Path(environ.get('COPILOT_HOME') or home / '.copilot') / 'hooks' / 'agent-eval-intake.json',
                }[host].expanduser()
    project = Path(project or Path.cwd()).expanduser().resolve()
    return project / {'claude-code': '.claude/settings.local.json', 'codex': '.codex/hooks.json',
                      'github-copilot': '.github/copilot/settings.local.json'}[host]


def hook_command(host, store, event):
    return ' '.join([shlex.quote(sys.executable), shlex.quote(str(SCRIPTS / 'intake.py')), 'record',
                     '--host', host, '--event', event, '--store', shlex.quote(str(store))])


def handler(host, command):
    if host == 'github-copilot':
        return {'type': 'command', 'bash': command, 'timeoutSec': 10}
    # Codex caps a SessionEnd hook at 3 seconds (observed with codex-cli 0.177.1); Claude Code allows more if asked.
    return {'type': 'command', 'command': command, 'timeout': 3 if host == 'codex' else 10}


def merged(host, path, addition, event, copilot_file):
    """The configuration with the intake hook added, or None when it is already there. Nothing is removed; anything
    that cannot be merged without guessing is refused."""
    if path.exists():
        try:
            document = json.loads(path.read_text())
        except ValueError as error:
            raise ValueError(f'{path} is not plain JSON ({error}); add the hook by hand') from None
        if not isinstance(document, dict):
            raise ValueError(f'{path} does not hold a JSON object; add the hook by hand')
    else:
        document = {'version': 1} if copilot_file else {}
    if copilot_file and document.get('version') != 1:
        raise ValueError(f'{path} is not a version 1 Copilot hook file; add the hook by hand')
    result = json.loads(json.dumps(document))
    hooks = result.setdefault('hooks', {})
    if not isinstance(hooks, dict) or not isinstance(hooks.setdefault(event, []), list):
        raise ValueError(f'{path}: hooks.{event} is not a list; add the hook by hand')
    nested = host != 'github-copilot'  # Claude Code and Codex group handlers under a matcher; Copilot lists them
    present = []
    for item in hooks[event]:
        group = item.get('hooks') if nested and isinstance(item, dict) else [item]
        if not isinstance(group, list):
            raise ValueError(f'{path}: an entry under hooks.{event} has no hooks list; add the hook by hand')
        present += [h for h in group if isinstance(h, dict)]
    key = 'bash' if host == 'github-copilot' else 'command'
    if any(h.get(key) == addition[key] for h in present):
        return None
    others = [h.get(key) for h in present if 'intake.py' in str(h.get(key)) and ' record' in str(h.get(key))]
    if others:
        raise ValueError(f'{path} already runs another intake hook under {event}: {others[0]}; '
                         'remove it or edit it by hand')
    hooks[event].append({'hooks': [addition]} if nested else addition)
    return result


NEXT_STEP = {
    'claude-code': 'Claude Code reads it at the next session start. Copilot CLI also runs hooks from a project\'s '
                   '.claude/settings.json and settings.local.json in a trusted folder; intake records such a run as a '
                   'Copilot session, once.',
    'codex': 'Codex runs a hook from hooks.json only after you review and trust it: start codex, open /hooks and trust '
             'this one. Until then it does not run.',
    'github-copilot': 'Copilot CLI loads it at the next session start; a repository hook runs only in a folder you trust.',
}


def install_hook(host, scope, store, project=None, dry_run=True, environ=None, event=None):
    """Add the intake hook to one host's configuration. Returns the report printed for the owner."""
    environ = os.environ if environ is None else environ
    event = event or INSTALL[host]
    if event not in HOST_EVENTS[host]:
        raise ValueError(f"{host} configuration names these events: {', '.join(HOST_EVENTS[host])}")
    path = hook_file(host, scope, project, environ)
    addition = handler(host, hook_command(host, store, event))
    copilot_file = host == 'github-copilot' and scope == 'user'
    result = merged(host, path, addition, event, copilot_file)
    lines = [f'Host: {host}; scope: {scope}; file: {path} ({"exists" if path.exists() else "new"})',
             f'Event: {event}; store: {store}']
    if result is None:
        return '\n'.join(lines + ['The intake hook is already installed there; nothing to add.']) + '\n'
    before = path.read_text().splitlines(keepends=True) if path.exists() else []
    after = (json.dumps(result, indent=2) + '\n').splitlines(keepends=True)
    lines += [f'Adds under hooks.{event}:', json.dumps(addition, indent=2), 'Diff:',
              ''.join(difflib.unified_diff(before, after, str(path), str(path))).rstrip('\n')]
    if result.get('disableAllHooks') is True:
        lines.append(f'Note: {path} sets disableAllHooks; the hook will not run until that is removed.')
    if dry_run:
        lines.append('Dry run: nothing written. Run again without --dry-run to write it.')
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + '.intake-tmp')
        temporary.write_text(''.join(after))
        if path.exists():
            shutil.copymode(path, temporary)
        os.replace(temporary, path)
        lines.append(f'Written: {path}')
    lines.append(NEXT_STEP[host])
    return '\n'.join(lines) + '\n'


# ---------------------------------------------------------------------------------------------------- main

def main():
    commands = [index for index, value in enumerate(sys.argv[1:], 1)
                if value in {'record', 'list', 'draft', 'split', 'install-hook'}]
    if commands and sys.argv[commands[0]] == 'record':
        # A hook's command: parsed quietly so that no mistake in it can print to the host or fail it.
        sys.exit(record(sys.argv[1:commands[0]] + sys.argv[commands[0] + 1:]))
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--profile', help="Bundle or project specifics: a path, a sibling skill's name, or 'none'")
    parser.add_argument('--store', type=Path, help="Defaults to the profile's store, else ~/.agent/agent-eval")
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('record', help='Run by a host hook: index the session its JSON payload on stdin names')
    listed = sub.add_parser('list', help='Show indexed sessions, newest first')
    listed.add_argument('--project', type=Path, help='Only this project (a worktree counts as its main checkout)')
    listed.add_argument('--host', choices=HOSTS)
    listed.add_argument('--since', help='ISO date or time; recorded on or after')
    listed.add_argument('--until', help='ISO date or time; recorded on or before')
    listed.add_argument('--unreviewed', action='store_true',
                        help='Only sessions no review run in the store has extracted and no draft cites')
    listed.add_argument('--json', action='store_true')
    drafting = sub.add_parser('draft', help='Write a draft case from one reviewed session')
    drafting.add_argument('--entry', help='An index entry id (or a unique prefix) from list')
    drafting.add_argument('--session', type=Path)
    drafting.add_argument('--format', choices=('claude', 'copilot', 'exec', 'rollout'))
    drafting.add_argument('--id', dest='case_id', help='Case id; defaults to the host and the session id')
    drafting.add_argument('--review', type=Path, help='The review this case came from: its run directory or file')
    drafting.add_argument('--output', type=Path, help='Exact new file; defaults to <store>/<project-id>/cases/<id>.json')
    drafting.add_argument('--fixture-from-git', type=Path, metavar='REPO',
                          help='Materialise the starting commit from this repository as the case fixture')
    drafting.add_argument('--commit', help="Starting commit for the fixture; defaults to the one the session recorded")
    splitting = sub.add_parser('split', help="Assign a stable train/held-out split to a suite's active cases")
    splitting.add_argument('--suite', type=Path, required=True)
    splitting.add_argument('--catalogue', type=Path, help="Capability catalogue for a suite with routes; default the profile's")
    splitting.add_argument('--seed', type=int, default=0)
    splitting.add_argument('--fraction', type=float, default=0.3, help='Held-out share of each stratum (default 0.3)')
    splitting.add_argument('--stratify', default='category', help='Case field to stratify by (default category)')
    splitting.add_argument('--write', action='store_true', help='Also record each split in the suite file itself')
    splitting.add_argument('--allow-public-held-out', action='store_true')
    installing = sub.add_parser('install-hook', help="Add the record hook to a host's configuration")
    installing.add_argument('--host', choices=HOSTS, required=True)
    installing.add_argument('--scope', choices=('user', 'project'), required=True)
    installing.add_argument('--project', type=Path, help='Project root for --scope project; default the working directory')
    installing.add_argument('--event', choices=sorted(EVENTS), help='Override the event the hook runs on')
    installing.add_argument('--dry-run', action='store_true', help='Print what would be added and where; write nothing')
    args = parser.parse_args()
    try:
        store = resolve_store(args.store, args.profile)
        if args.command == 'list':
            rows, bad = listing(store, args.project, args.host, args.since, args.until, args.unreviewed)
            if args.json:
                print(json.dumps(rows, indent=2))
            else:
                print(f'{len(rows)} sessions in {store / INDEX}' + (f'; {bad} unreadable lines skipped' if bad else ''))
                for line in table(rows):
                    print(line)
        elif args.command == 'draft':
            if args.entry and args.session:
                raise ValueError('Name the session once: --entry or --session')
            if args.commit and not args.fixture_from_git:
                raise ValueError('--commit names the fixture\'s starting commit; give --fixture-from-git too')
            path, document = draft(store, args.session, args.format, args.entry, args.case_id, args.review,
                                   args.output, args.fixture_from_git, args.commit)
            if args.output:
                from evaluate import repository_exposure
                if repository_exposure(path):
                    print(f'Warning: {path} is inside a Git repository with a remote; a draft holds a private prompt',
                          file=sys.stderr)
            print(path)
            for warning in document['draft']['warnings']:
                print(f'Warning: {warning}', file=sys.stderr)
            print('Next: ' + ' '.join(document['draft']['next']), file=sys.stderr)
        elif args.command == 'split':
            from evaluate import load, load_profile
            catalogue = args.catalogue or load_profile(args.profile).get('catalogue')
            done, target, exposure = split(args.suite, store, args.seed, args.fraction, args.stratify, args.write,
                                           args.allow_public_held_out, load(catalogue) if catalogue else None)
            print(f"Split of {len(done['train']) + len(done['held_out'])} active cases (seed {done['seed']}, "
                  f"fraction {done['fraction']}, by {done['stratify']}); written to {target}")
            print('A proposer may read (train): ' + (', '.join(done['train']) or 'none'))
            print('Scores only, never their content (held-out): ' + (', '.join(done['held_out']) or 'none'))
            if done['kept_as_declared']:
                print('Kept as the suite declares: ' + ', '.join(done['kept_as_declared']))
            print(f'Suite {"updated" if args.write else "unchanged; pass --write to record each split in it"}: {done["suite"]}')
            if exposure and not args.write:
                print(f'Warning: {exposure}', file=sys.stderr)
        elif args.command == 'install-hook':
            print(install_hook(args.host, args.scope, store, args.project, args.dry_run, event=args.event), end='')
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.exit(2, f'{error}\n')


if __name__ == '__main__':
    main()
