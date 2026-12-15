#!/usr/bin/env python3
"""Reference adapter: run one case headlessly in a fresh workspace and a clean home, and capture the session.

Reads the runner's request on stdin ({case_id, prompt, context, fixture?, attempt?})
and prints one unjudged observation. It captures; it does not judge. Extract the
captured session with session.py and judge it before scoring.

The agent works in a fresh copy of the fixture, with a new empty home directory
(HOME and the host's configuration home), so your own instructions, memory,
installed skills and earlier sessions are out of its reach. `--skill` installs a
skill directory in that home: with none, the run is the no-skill arm. The host
CLI gets a short list of environment variables, never your whole environment:
name anything else with `--pass-env`. Neither path says anything about the
measurement; both move into the artifacts directory when the run ends. It refuses
a workspace or a skill that holds a rubric, a workspace that holds the eval skill,
and a working path that carries a revealing word.
Arguments after `--` go to the host CLI unchanged: permissions, sandbox and model
are the operator's choice, never defaults here.
"""
import argparse
import datetime
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

from session import claude_reported, copilot_reported, extract, measured

# Headless invocations, read from each CLI's own --help (claude 2.1, codex-cli 0.177,
# copilot 1.0). `session` is the format session.py reads. For claude and copilot, --session-id
# sets the id of the new session, which names the file the host saves.
# `variable` moves the host's configuration home; `config` and `skills` are where that home and
# the user-level skills sit under HOME. `credentials` are the host's own login variables, passed
# when set; `credential_files` are the only files `--credential-file` will copy into the home.
HOSTS = {
    'claude-code': {'bin': 'claude', 'session': 'claude',
                    'argv': lambda prompt, session_id: ['-p', prompt, '--output-format', 'json', '--session-id', session_id],
                    'variable': 'CLAUDE_CONFIG_DIR', 'config': '.claude', 'skills': '.claude/skills',
                    'credentials': ('ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'CLAUDE_CODE_OAUTH_TOKEN'), 'credential_files': ()},
    'codex': {'bin': 'codex', 'session': 'exec',
              'argv': lambda prompt, session_id: ['exec', '--json', '--skip-git-repo-check', prompt],
              'variable': 'CODEX_HOME', 'config': '.codex', 'skills': '.agents/skills',
              'credentials': ('CODEX_API_KEY',), 'credential_files': ('auth.json',)},
    'github-copilot': {'bin': 'copilot', 'session': 'copilot',
                       'argv': lambda prompt, session_id: ['-p', prompt, '--output-format', 'json', '--session-id', session_id],
                       'variable': 'COPILOT_HOME', 'config': '.copilot', 'skills': '.copilot/skills',
                       'credentials': ('COPILOT_GITHUB_TOKEN',), 'credential_files': ()},
}
# What every host CLI is given from the adapter's own environment, when set: how to find programs, the
# locale, where temporary files go, and how to reach the network. No token is on this list.
ENVIRONMENT = ('PATH', 'LANG', 'LANGUAGE', 'TERM', 'TZ', 'TMPDIR', 'TEMP', 'TMP', 'USER', 'LOGNAME', 'SHELL',
               'HTTPS_PROXY', 'HTTP_PROXY', 'NO_PROXY', 'ALL_PROXY', 'https_proxy', 'http_proxy', 'no_proxy', 'all_proxy',
               'SSL_CERT_FILE', 'SSL_CERT_DIR', 'NODE_EXTRA_CA_CERTS')
RUBRIC = (b'"outcome_criteria"', b'outcome_criteria:')
# An agent reads its working directory. Any of these in the path says it is being measured, or as which variant.
REVEALING = ('eval', 'test', 'judge', 'rubric', 'score', 'benchmark', 'experiment', 'candidate', 'baseline')


def exposures(tree):
    """What an agent given this tree could read that it should not: (eval skill directories, files holding a rubric)."""
    skills, rubrics = [], []
    for path in [tree, *tree.rglob('*')]:
        if path.is_dir():
            if path.name == 'agent-eval' and (path / 'SKILL.md').is_file():
                skills.append(path)
        elif path.suffix in {'.json', '.jsonl', '.yaml', '.yml'} and path.is_file() and path.stat().st_size < 5_000_000 \
                and any(mark in path.read_bytes() for mark in RUBRIC):
            rubrics.append(path)
    return skills, rubrics


def rubric_paths(workspace):
    """What an agent working here could read that it must not: the eval skill or a suite."""
    skills, rubrics = exposures(workspace)
    return sorted(skills + rubrics)


def checked_skills(sources, allow_eval_skill=False):
    """The skill directories to install, resolved. A rubric is never installed; the eval skill only when allowed by name."""
    found = []
    for source in sources:
        source = Path(source).expanduser().resolve()
        if not (source / 'SKILL.md').is_file():
            raise ValueError(f'--skill takes a skill directory holding SKILL.md: {source}')
        skills, rubrics = exposures(source)
        if rubrics:
            raise ValueError(f'The skill {source} holds a rubric, which is never installed for the agent: '
                             + ', '.join(str(path.relative_to(source)) for path in rubrics))
        if skills and not allow_eval_skill:
            raise ValueError(f'The skill {source} is or holds the eval skill: install it only when it is the skill under '
                             'test, with --allow-eval-skill, and say so in --isolation')
        if source.name in {other.name for other in found}:
            raise ValueError(f'Two skills are named {source.name}: each is installed under its directory name')
        found.append(source)
    return found


def host_environment(host, ambient, passed=(), home=None):
    """The variables the host CLI gets, never the whole ambient environment. `home` is the clean home, None to keep the user's."""
    spec = HOSTS[host]
    missing = [name for name in passed if name not in ambient]
    if missing:
        raise ValueError('--pass-env names a variable that is not set: ' + ', '.join(missing))
    kept = (*ENVIRONMENT, *spec['credentials'], *passed, *(() if home else ('HOME', spec['variable'])))
    env = {name: value for name, value in ambient.items() if name in kept or name.startswith('LC_')}
    if home:
        env.update({'HOME': str(home), spec['variable']: str(home / spec['config'])})
    return env


def case_directory(case_id):
    return hashlib.sha256(case_id.encode()).hexdigest()[:12]


def revealing(path):
    """The revealing words a path carries, in any case and inside longer words: `latest` says `test`."""
    return [word for word in REVEALING if word in str(path).lower()]


def home_root_default(ambient):
    """Where clean homes are made unless --home-root says otherwise: the user's cache directory, not the system
    temporary directory, because Codex will not set up its helper commands in a home under the latter."""
    cache = ambient.get('XDG_CACHE_HOME') or str(Path(ambient.get('HOME') or Path.home()) / '.cache')
    return Path(cache).expanduser() / 'agent-homes'


def neutral_workspace(root=None, allow_revealing=False, kind='work'):
    """A new path for the agent's workspace or home, outside the artifacts. Returns it uncreated, with the words it gives away."""
    root = Path(root or tempfile.gettempdir()).expanduser().resolve()
    workspace = root / (f'{kind}-' + uuid.uuid4().hex[:12])  # hex digits cannot spell a revealing word
    words = revealing(workspace)
    if words and not allow_revealing:
        option = '--workspace-root' if kind == 'work' else '--home-root'
        raise ValueError(f'The agent would {"work in" if kind == "work" else "have its home at"} {workspace}, a path that says '
                         f'{", ".join(words)}: choose another {option}, or pass --allow-revealing-path and say so in --isolation')
    return workspace, words


def tree_digest(root):
    """SHA-256 over a tree's sorted relative paths and their bytes; a symlink counts as its target path, unfollowed."""
    digest = hashlib.sha256()
    for path in sorted(root.rglob('*'), key=lambda found: found.relative_to(root).as_posix()):
        name = path.relative_to(root).as_posix().encode()
        if path.is_symlink():
            target = os.readlink(path).encode()
            digest.update(b'link\0%s\0%d\0%s' % (name, len(target), target))
        elif path.is_dir():
            digest.update(b'dir\0%s\0' % name)
        elif path.is_file():
            digest.update(b'file\0%s\0%d\0' % (name, path.stat().st_size))
            with path.open('rb') as stream:
                for block in iter(lambda: stream.read(1 << 20), b''):
                    digest.update(block)
    return digest.hexdigest()


def host_version(binary, cwd, timeout=None, env=None):
    """First line of `<bin> --version`: best effort, None when the CLI does not answer."""
    try:
        result = subprocess.run([binary, '--version'], cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, timeout=min(10, timeout or 10), env=env)
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = result.stdout.strip().splitlines()
    return lines[0].strip() if result.returncode == 0 and lines else None


def config_home(host, ambient, home=None):
    """Where the host keeps its sessions: inside the clean home, else where the user's environment puts it."""
    spec = HOSTS[host]
    return home / spec['config'] if home else Path(ambient.get(spec['variable']) or Path.home() / spec['config']).expanduser()


def claude_transcript(session_id, config):
    """Claude Code saves a session as <config>/projects/<project-slug>/<session-id>.jsonl."""
    found = list((config / 'projects').glob(f'*/{session_id}.jsonl'))
    return found[0] if len(found) == 1 else None


def copilot_log(session_id, config):
    """Copilot CLI saves a session's event log as <COPILOT_HOME>/session-state/<session-id>/events.jsonl."""
    return config / 'session-state' / session_id / 'events.jsonl'


def codex_rollout(text, config):
    """Codex saves a thread as <CODEX_HOME>/sessions/<date>/rollout-<time>-<thread-id>.jsonl; its stream opens with the id."""
    thread = next((row.get('thread_id') for row in records(text) if row.get('type') == 'thread.started'), None)
    found = list((config / 'sessions').rglob(f'rollout-*-{thread}.jsonl')) if isinstance(thread, str) and thread else []
    return found[0] if len(found) == 1 else None


def records(text):
    """The JSON objects a host printed: one document, a list of them, or one per line."""
    try:
        whole = json.loads(text)
        rows = whole if isinstance(whole, list) else [whole]
    except ValueError:
        rows = []
        for line in text.splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    return [row for row in rows if isinstance(row, dict)]


def copilot_records(text):
    """How many session records Copilot CLI JSONL holds. The `result` line that closes its output is not one."""
    return sum(isinstance(row.get('type'), str) and row['type'] != 'result' for row in records(text))


def printed_totals(host, text):
    """The host's own closing totals on stdout: Claude Code's result object, Copilot CLI's result line. Codex prints none."""
    result = next((row for row in reversed(records(text)) if row.get('type') == 'result'), None)
    if result and host == 'claude-code':
        found = claude_reported(result.get('modelUsage'), result.get('total_cost_usd'), result.get('duration_api_ms'))
        return {**found, **({'turns': result['num_turns']} if type(result.get('num_turns')) is int else {})} or None
    if result and host == 'github-copilot' and isinstance(result.get('usage'), dict):
        return copilot_reported(result['usage']) or None
    return None


def captured_usage(paths, format, printed=None):
    """Tokens and working time the captured session records, with the host's own totals beside them."""
    sources, notes = [], []
    for path in paths:
        try:
            sources.append(extract(path, format))
        except ValueError as error:
            notes.append(f'Not read for usage: {error}')
    usage = measured(sources)
    del usage['definitions']  # the session review guide gives them; an observation row stays short
    usage['notes'] = notes + usage['notes']
    if printed:
        usage['reported'].append({'source': 'stdout', **printed})
        if usage['tokens'] is not None and printed.get('total_tokens') not in (None, usage['tokens']):
            usage['notes'].append(f"The host printed a total of {printed['total_tokens']} tokens; the session records sum to "
                                  f"{usage['tokens']}")
    return usage


def run(request, host, artifacts, fixture=None, binary=None, extra=(), timeout=None, workspace_root=None, allow_revealing=False,
        home_root=None, keep_home=False, skills=(), pass_env=(), credential_files=(), allow_eval_skill=False, ambient=None):
    case_id = request['case_id']
    spec = HOSTS[host]
    ambient = dict(os.environ if ambient is None else ambient)
    attempt = request.get('attempt')
    if attempt is not None and (type(attempt) is not int or attempt < 1):
        raise ValueError('attempt must be a positive whole number')
    # Everything that can be refused is refused here, before a directory exists.
    fixture = request.get('fixture') or request.get('context', {}).get('fixture') or fixture
    if fixture:
        fixture = Path(fixture).expanduser()
        if not fixture.is_dir():
            raise ValueError(f'The fixture is not a directory: {fixture}')
        exposed = rubric_paths(fixture)
        if exposed:
            raise ValueError('The workspace exposes the eval skill or a rubric: ' + ', '.join(str(p.relative_to(fixture)) for p in exposed))
    skills = checked_skills(skills, allow_eval_skill)
    credential_files = [Path(file).expanduser() for file in credential_files]
    if keep_home and (skills or credential_files):
        raise ValueError('--skill and --credential-file need the clean home: nothing is written into your own')
    for file in credential_files:
        if file.name not in spec['credential_files'] or not file.is_file():
            raise ValueError(f'--credential-file copies only an existing {" or ".join(spec["credential_files"]) or "(no file)"} for {host}: '
                             f'{file}. Pass a login variable instead: {", ".join(spec["credentials"])}')
    host_environment(host, ambient, pass_env)
    running, words = neutral_workspace(workspace_root, allow_revealing)
    home, home_words = (None, []) if keep_home else neutral_workspace(home_root or home_root_default(ambient), allow_revealing, 'home')
    # A case id can name the expected answer: keep the artifact path opaque too. Each attempt gets its own.
    target = artifacts / (case_directory(case_id) + (f'-{attempt}' if attempt else ''))
    target.mkdir(parents=True, exist_ok=False)
    workspace, kept_home = target / 'workspace', target / 'home'
    session_id = str(uuid.uuid4())
    command = [binary or spec['bin'], *spec['argv'](request['prompt'], session_id), *extra]
    env = host_environment(host, ambient, pass_env, home)
    gaps = [f'The agent worked in a path that says {", ".join(words)}: it could tell it was being measured'] if words else []
    if home_words:
        gaps.append(f'The agent\'s home was at a path that says {", ".join(home_words)}: it could tell it was being measured')
    if keep_home:
        gaps.append('The host ran with your own home: its instructions, memory, installed skills and earlier sessions were in reach')
    if any(exposures(source)[0] for source in skills):
        gaps.append('The eval skill was installed for the agent')
    if home and host == 'codex' and home.is_relative_to(Path(tempfile.gettempdir()).resolve()):
        # Observed with codex-cli 0.177.1: it then warns and leaves `apply_patch` off the agent's PATH.
        gaps.append('Codex does not set up its helper commands in a home under the system temporary directory: '
                    'give --home-root a directory outside it')
    installed, copied = [], []
    try:
        if fixture:
            shutil.copytree(fixture, running, symlinks=True)
        else:
            running.mkdir(parents=True)
        if home:
            (home / spec['config']).mkdir(parents=True)
            for source in skills:
                place = Path(spec['skills']) / source.name
                shutil.copytree(source, home / place, symlinks=True)
                installed.append({'name': source.name, 'source': str(source), 'installed': str(place), 'sha256': tree_digest(home / place)})
            for file in credential_files:
                copied.append(home / spec['config'] / file.name)
                shutil.copy(file, copied[-1])
        started_from = tree_digest(running)
        version = host_version(command[0], target, timeout, env)  # asked outside the workspace, which must start untouched
        started = time.monotonic()
        # When the agent was launched: a proposal registered after this did not precede the run.
        started_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
        result = unusable = None
        try:
            # No standard input: Codex would append whatever it could read there to the prompt.
            result = subprocess.run(command, cwd=running, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                    timeout=timeout, env=env)
            (target / 'stdout.txt').write_text(result.stdout)
            (target / 'stderr.txt').write_text(result.stderr)
            if result.returncode:
                # Possibly the agent's own failure: a gap for the judge, not an unusable run.
                gaps.append(f'{spec["bin"]} exited {result.returncode}; see stderr.txt')
        except subprocess.TimeoutExpired:
            gaps.append(f'{spec["bin"]} timed out after {timeout} s')
            unusable = 'timeout'
        except OSError as error:
            gaps.append(f'{spec["bin"]} could not be launched: {error}')
            unusable = 'adapter_error'
        minutes = (time.monotonic() - started) / 60
    finally:
        # Kept for the judge whatever happened, and nothing is left behind under the neutral roots. A login is never kept.
        for file in copied:
            file.unlink(missing_ok=True)
        if running.exists():
            shutil.move(running, workspace)
        if home and home.exists():
            shutil.move(home, kept_home)
    config = config_home(host, ambient, kept_home if home else None)
    session, sources, saved, measure = None, [], None, None
    if host == 'codex' and result is not None:
        session = target / 'session.jsonl'
        session.write_text(result.stdout)
        saved = codex_rollout(result.stdout, config)
        if saved:
            shutil.copy(saved, target / 'rollout.jsonl')
            measure = (target / 'rollout.jsonl', 'rollout')  # the same tokens as the stream, and timestamps besides
    elif host == 'claude-code':
        saved = claude_transcript(session_id, config)
        if saved:
            session = target / 'session.jsonl'
            shutil.copy(saved, session)
            children = saved.parent / saved.stem / 'subagents'
            if children.is_dir():
                shutil.copytree(children, target / 'session' / 'subagents')
                sources = sorted((target / 'session' / 'subagents').glob('*.jsonl'))
        else:
            gaps.append(f'No saved Claude Code transcript found for session {session_id}')
    elif host == 'github-copilot':
        saved = copilot_log(session_id, config)
        session = target / 'session.jsonl'
        if saved.is_file() and copilot_records(saved.read_text(errors='replace')):
            shutil.copy(saved, session)
        elif result is not None and copilot_records(result.stdout):
            session.write_text(result.stdout)  # the same records, as --output-format json prints them
            gaps.append(f'No saved Copilot CLI event log at {saved}; the session is its JSON output')
        else:
            session = None
            gaps.append(f'No Copilot CLI session records, neither at {saved} nor in its output')
    measure = measure or (session, spec['session'])
    usage = captured_usage([measure[0], *sources] if session else [], measure[1], printed_totals(host, result.stdout) if result else None)
    observation = {'case_id': case_id, **({'attempt': attempt} if attempt else {}),
                   **({'unusable': unusable} if unusable else {}), 'complete': False,
                   'coverage': {key: False for key in ['invocations', 'actions', 'questions', 'decisions']},
                   'provenance': f'adapter:{host}:{target.resolve()}', 'rubric_exposed': None,
                   # Wall time is this adapter's clock around the whole CLI process; tokens are what the session records.
                   'cost': {'wall_minutes': round(minutes, 3), **({'tokens': usage['tokens']} if usage['tokens'] is not None else {})},
                   # `workspace` is where the files are now; the session's own paths name `ran_in`.
                   'capture': {'host': host, 'host_version': version, 'workspace': str(workspace.resolve()),
                               'ran_in': str(running), 'fixture_sha256': started_from, 'started_at': started_at,
                               'home': {'mode': 'clean', 'path': str(kept_home.resolve()), 'ran_as': str(home), 'variable': spec['variable'],
                                        'config': str((kept_home / spec['config']).resolve())} if home else {'mode': 'kept'},
                               'skills': installed, 'credential_files': [file.name for file in credential_files],
                               'environment': sorted(env),  # names only, never values
                               'session': str(session.resolve()) if session else None,
                               'session_format': spec['session'] if session else None,
                               **({'saved_session': str((target / 'rollout.jsonl').resolve()) if saved else None,
                                   'saved_session_format': 'rollout' if saved else None} if host == 'codex' else {}),
                               # How the host process ended, for a reader that must not parse the gap texts.
                               'host_exit': {'status': result.returncode if result is not None else None,
                                             'timed_out': unusable == 'timeout', 'launched': unusable != 'adapter_error'},
                               'usage': usage, 'host_arguments': list(extra), 'gaps': gaps}}
    (target / 'observation.json').write_text(json.dumps(observation, indent=2) + '\n')
    return observation


def main():
    argv = sys.argv[1:]
    extra = argv[argv.index('--') + 1:] if '--' in argv else []
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--host', choices=sorted(HOSTS), required=True)
    parser.add_argument('--artifacts', type=Path, required=True, help='Directory for this run; each case gets a new subdirectory')
    parser.add_argument('--fixture', type=Path, help="Prepared project copied into each case's workspace; the request's fixture overrides it")
    parser.add_argument('--bin', help='Host CLI executable, when not on PATH under its usual name')
    parser.add_argument('--timeout', type=float, help='Seconds; keep it under the runner timeout so the capture is still written')
    parser.add_argument('--workspace-root', type=Path, help='Where the agent works, in a fresh directory; default: the system temporary directory')
    parser.add_argument('--home-root', type=Path, help='Where the clean home is made; default: $XDG_CACHE_HOME/agent-homes, else ~/.cache/agent-homes')
    parser.add_argument('--keep-home', action='store_true',
                        help='Run with your own HOME and host configuration instead of a clean home; recorded as a capture gap')
    parser.add_argument('--skill', type=Path, action='append', default=[],
                        help="Skill directory to install in the clean home's user-level skill location; repeat for more")
    parser.add_argument('--allow-eval-skill', action='store_true', help='Let --skill install the eval skill, when it is the skill under test')
    parser.add_argument('--pass-env', action='append', default=[], metavar='NAME',
                        help='Environment variable to give the host CLI besides the documented list; repeat for more')
    parser.add_argument('--credential-file', type=Path, action='append', default=[],
                        help="Login file copied into the clean home for the run and removed after it: Codex's auth.json only")
    parser.add_argument('--allow-revealing-path', action='store_true',
                        help='Run even though the working or home path carries one of: ' + ', '.join(REVEALING))
    args = parser.parse_args(argv[:argv.index('--')] if '--' in argv else argv)
    try:
        observation = run(json.load(sys.stdin), args.host, args.artifacts.expanduser(), args.fixture, args.bin, extra, args.timeout,
                          workspace_root=args.workspace_root, allow_revealing=args.allow_revealing_path, home_root=args.home_root,
                          keep_home=args.keep_home, skills=args.skill, pass_env=args.pass_env,
                          credential_files=args.credential_file, allow_eval_skill=args.allow_eval_skill)
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.exit(2, f'{error}\n')
    print(json.dumps(observation))


if __name__ == '__main__':
    main()
