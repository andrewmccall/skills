#!/usr/bin/env python3
"""Reference adapter: run one case headlessly in a fresh workspace and capture the session.

Reads the runner's request on stdin ({case_id, prompt, context, attempt?}) and
prints one unjudged observation. It captures; it does not judge. Extract the
captured session with session.py and judge it before scoring.

Give it a prepared project as the fixture, with the variant under test already
installed in it. The agent works in a fresh directory whose path says nothing
about the measurement; the workspace moves into the artifacts directory when the
run ends. It refuses a workspace that holds the eval skill or a rubric, and a
working path that carries a revealing word.
Arguments after `--` go to the host CLI unchanged: permissions, sandbox and model
are the operator's choice, never defaults here.
"""
import argparse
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

# Headless invocations, read from each CLI's own --help (claude 2.1, codex-cli 0.177,
# copilot 1.0). `session` is the format session.py reads. For claude and copilot, --session-id
# sets the id of the new session, which names the file the host saves.
HOSTS = {
    'claude-code': {'bin': 'claude', 'session': 'claude',
                    'argv': lambda prompt, session_id: ['-p', prompt, '--output-format', 'json', '--session-id', session_id]},
    'codex': {'bin': 'codex', 'session': 'exec',
              'argv': lambda prompt, session_id: ['exec', '--json', '--skip-git-repo-check', prompt]},
    'github-copilot': {'bin': 'copilot', 'session': 'copilot',
                       'argv': lambda prompt, session_id: ['-p', prompt, '--output-format', 'json', '--session-id', session_id]},
}
RUBRIC = (b'"outcome_criteria"', b'outcome_criteria:')
# An agent reads its working directory. Any of these in the path says it is being measured, or as which variant.
REVEALING = ('eval', 'test', 'judge', 'rubric', 'score', 'benchmark', 'experiment', 'candidate', 'baseline')


def rubric_paths(workspace):
    """What an agent working here could read that it must not: the eval skill or a suite."""
    found = []
    for path in workspace.rglob('*'):
        if path.is_dir():
            if path.name == 'agent-eval' and (path / 'SKILL.md').is_file():
                found.append(path)
        elif path.suffix in {'.json', '.jsonl', '.yaml', '.yml'} and path.is_file() and path.stat().st_size < 5_000_000 \
                and any(mark in path.read_bytes() for mark in RUBRIC):
            found.append(path)
    return found


def case_directory(case_id):
    return hashlib.sha256(case_id.encode()).hexdigest()[:12]


def revealing(path):
    """The revealing words a path carries, in any case and inside longer words: `latest` says `test`."""
    return [word for word in REVEALING if word in str(path).lower()]


def neutral_workspace(root=None, allow_revealing=False):
    """A new path to run the agent in, outside the artifacts. Returns it uncreated, with the words it gives away."""
    root = Path(root or tempfile.gettempdir()).expanduser().resolve()
    workspace = root / ('work-' + uuid.uuid4().hex[:12])  # hex digits cannot spell a revealing word
    words = revealing(workspace)
    if words and not allow_revealing:
        raise ValueError(f'The agent would work in {workspace}, a path that says {", ".join(words)}: choose another '
                         '--workspace-root, or pass --allow-revealing-path and say so in --isolation')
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


def host_version(binary, cwd, timeout=None):
    """First line of `<bin> --version`: best effort, None when the CLI does not answer."""
    try:
        result = subprocess.run([binary, '--version'], cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, timeout=min(10, timeout or 10))
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = result.stdout.strip().splitlines()
    return lines[0].strip() if result.returncode == 0 and lines else None


def claude_transcript(session_id, config=None):
    """Claude Code saves a session as <config>/projects/<project-slug>/<session-id>.jsonl."""
    found = list(((config or Path.home() / '.claude') / 'projects').glob(f'*/{session_id}.jsonl'))
    return found[0] if len(found) == 1 else None


def copilot_log(session_id, home=None):
    """Copilot CLI saves a session's event log as <COPILOT_HOME>/session-state/<session-id>/events.jsonl."""
    home = Path(home or os.environ.get('COPILOT_HOME') or Path.home() / '.copilot').expanduser()
    return home / 'session-state' / session_id / 'events.jsonl'


def copilot_records(text):
    """How many session records Copilot CLI JSONL holds. The `result` line that closes its output is not one."""
    count = 0
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        count += isinstance(row, dict) and isinstance(row.get('type'), str) and row['type'] != 'result'
    return count


def run(request, host, artifacts, fixture=None, binary=None, extra=(), timeout=None, claude_config=None,
        workspace_root=None, allow_revealing=False, copilot_home=None):
    case_id = request['case_id']
    spec = HOSTS[host]
    attempt = request.get('attempt')
    if attempt is not None and (type(attempt) is not int or attempt < 1):
        raise ValueError('attempt must be a positive whole number')
    running, words = neutral_workspace(workspace_root, allow_revealing)
    # A case id can name the expected answer: keep the artifact path opaque too. Each attempt gets its own.
    target = artifacts / (case_directory(case_id) + (f'-{attempt}' if attempt else ''))
    target.mkdir(parents=True, exist_ok=False)
    workspace = target / 'workspace'
    fixture = request.get('context', {}).get('fixture') or fixture
    session_id = str(uuid.uuid4())
    command = [binary or spec['bin'], *spec['argv'](request['prompt'], session_id), *extra]
    gaps = [f'The agent worked in a path that says {", ".join(words)}: it could tell it was being measured'] if words else []
    try:
        if fixture:
            shutil.copytree(Path(fixture).expanduser(), running, symlinks=True)
        else:
            running.mkdir(parents=True)
        exposed = rubric_paths(running)
        if exposed:
            raise ValueError('The workspace exposes the eval skill or a rubric: ' + ', '.join(str(p.relative_to(running)) for p in exposed))
        started_from = tree_digest(running)
        version = host_version(command[0], target, timeout)  # asked outside the workspace, which must start untouched
        started = time.monotonic()
        result = unusable = None
        try:
            result = subprocess.run(command, cwd=running, capture_output=True, text=True, timeout=timeout)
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
        # Kept for the judge whatever happened, and nothing is left behind under the neutral root.
        if running.exists():
            shutil.move(running, workspace)
    session = None
    if host == 'codex' and result is not None:
        session = target / 'session.jsonl'
        session.write_text(result.stdout)
    elif host == 'claude-code':
        saved = claude_transcript(session_id, claude_config)
        if saved:
            session = target / 'session.jsonl'
            shutil.copy(saved, session)
            children = saved.parent / saved.stem / 'subagents'
            if children.is_dir():
                shutil.copytree(children, target / 'session' / 'subagents')
        else:
            gaps.append(f'No saved Claude Code transcript found for session {session_id}')
    elif host == 'github-copilot':
        saved = copilot_log(session_id, copilot_home)
        session = target / 'session.jsonl'
        if saved.is_file() and copilot_records(saved.read_text(errors='replace')):
            shutil.copy(saved, session)
        elif result is not None and copilot_records(result.stdout):
            session.write_text(result.stdout)  # the same records, as --output-format json prints them
            gaps.append(f'No saved Copilot CLI event log at {saved}; the session is its JSON output')
        else:
            session = None
            gaps.append(f'No Copilot CLI session records, neither at {saved} nor in its output')
    observation = {'case_id': case_id, **({'attempt': attempt} if attempt else {}),
                   **({'unusable': unusable} if unusable else {}), 'complete': False,
                   'coverage': {key: False for key in ['invocations', 'actions', 'questions', 'decisions']},
                   'provenance': f'adapter:{host}:{target.resolve()}', 'rubric_exposed': None,
                   'cost': {'wall_minutes': round(minutes, 3)},
                   # `workspace` is where the files are now; the session's own paths name `ran_in`.
                   'capture': {'host': host, 'host_version': version, 'workspace': str(workspace.resolve()),
                               'ran_in': str(running), 'fixture_sha256': started_from,
                               'session': str(session.resolve()) if session else None,
                               'session_format': spec['session'] if session else None,
                               'host_arguments': list(extra), 'gaps': gaps}}
    (target / 'observation.json').write_text(json.dumps(observation, indent=2) + '\n')
    return observation


def main():
    argv = sys.argv[1:]
    extra = argv[argv.index('--') + 1:] if '--' in argv else []
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--host', choices=sorted(HOSTS), required=True)
    parser.add_argument('--artifacts', type=Path, required=True, help='Directory for this run; each case gets a new subdirectory')
    parser.add_argument('--fixture', type=Path, help="Prepared project copied into each case's workspace; a case's context.fixture overrides it")
    parser.add_argument('--bin', help='Host CLI executable, when not on PATH under its usual name')
    parser.add_argument('--timeout', type=float, help='Seconds; keep it under the runner timeout so the capture is still written')
    parser.add_argument('--workspace-root', type=Path, help='Where the agent works, in a fresh directory; default: the system temporary directory')
    parser.add_argument('--copilot-home', type=Path, help='Where Copilot CLI saves sessions; default: $COPILOT_HOME, else ~/.copilot')
    parser.add_argument('--allow-revealing-path', action='store_true',
                        help='Run even though the working path carries one of: ' + ', '.join(REVEALING))
    args = parser.parse_args(argv[:argv.index('--')] if '--' in argv else argv)
    try:
        observation = run(json.load(sys.stdin), args.host, args.artifacts.expanduser(), args.fixture, args.bin, extra, args.timeout,
                          workspace_root=args.workspace_root, allow_revealing=args.allow_revealing_path,
                          copilot_home=args.copilot_home)
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.exit(2, f'{error}\n')
    print(json.dumps(observation))


if __name__ == '__main__':
    main()
