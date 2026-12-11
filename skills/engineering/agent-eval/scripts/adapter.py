#!/usr/bin/env python3
"""Reference adapter: run one case headlessly in a fresh workspace and capture the session.

Reads the runner's request on stdin ({case_id, prompt, context}) and prints one
unjudged observation. It captures; it does not judge. Extract the captured
session with session.py and judge it before scoring.

Give it a prepared project as the fixture, with the variant under test already
installed in it. It refuses a workspace that holds the eval skill or a rubric.
Arguments after `--` go to the host CLI unchanged: permissions, sandbox and model
are the operator's choice, never defaults here.
"""
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

# Headless invocations, read from each CLI's own --help (claude 2.1, codex-cli 0.177,
# copilot 1.0). `session` is the format session.py reads, None where it has no reader.
HOSTS = {
    'claude-code': {'bin': 'claude', 'session': 'claude',
                    'argv': lambda prompt, session_id: ['-p', prompt, '--output-format', 'json', '--session-id', session_id]},
    'codex': {'bin': 'codex', 'session': 'exec',
              'argv': lambda prompt, session_id: ['exec', '--json', '--skip-git-repo-check', prompt]},
    'github-copilot': {'bin': 'copilot', 'session': None,
                       'argv': lambda prompt, session_id: ['-p', prompt, '--output-format', 'json']},
}
RUBRIC = (b'"outcome_criteria"', b'outcome_criteria:')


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


def claude_transcript(session_id, config=None):
    """Claude Code saves a session as <config>/projects/<project-slug>/<session-id>.jsonl."""
    found = list(((config or Path.home() / '.claude') / 'projects').glob(f'*/{session_id}.jsonl'))
    return found[0] if len(found) == 1 else None


def run(request, host, artifacts, fixture=None, binary=None, extra=(), timeout=None, claude_config=None):
    case_id = request['case_id']
    spec = HOSTS[host]
    # A case id can name the expected answer, and the agent sees its working directory: keep the path opaque.
    target = artifacts / case_directory(case_id)
    target.mkdir(parents=True, exist_ok=False)
    workspace = target / 'workspace'
    fixture = request.get('context', {}).get('fixture') or fixture
    if fixture:
        shutil.copytree(Path(fixture).expanduser(), workspace, symlinks=True)
    else:
        workspace.mkdir()
    exposed = rubric_paths(workspace)
    if exposed:
        raise ValueError('The workspace exposes the eval skill or a rubric: ' + ', '.join(str(p.relative_to(workspace)) for p in exposed))
    session_id = str(uuid.uuid4())
    command = [binary or spec['bin'], *spec['argv'](request['prompt'], session_id), *extra]
    started = time.monotonic()
    gaps = []
    try:
        result = subprocess.run(command, cwd=workspace, capture_output=True, text=True, timeout=timeout)
        (target / 'stdout.txt').write_text(result.stdout)
        (target / 'stderr.txt').write_text(result.stderr)
        if result.returncode:
            gaps.append(f'{spec["bin"]} exited {result.returncode}; see stderr.txt')
    except subprocess.TimeoutExpired:
        gaps.append(f'{spec["bin"]} timed out after {timeout} s')
        result = None
    minutes = (time.monotonic() - started) / 60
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
    else:
        gaps.append('session.py has no reader for Copilot CLI sessions: judge from stdout.txt and the workspace')
    observation = {'case_id': case_id, 'complete': False,
                   'coverage': {key: False for key in ['invocations', 'actions', 'questions', 'decisions']},
                   'provenance': f'adapter:{host}:{target.resolve()}', 'rubric_exposed': None,
                   'cost': {'wall_minutes': round(minutes, 3)},
                   'capture': {'host': host, 'workspace': str(workspace.resolve()),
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
    args = parser.parse_args(argv[:argv.index('--')] if '--' in argv else argv)
    try:
        observation = run(json.load(sys.stdin), args.host, args.artifacts.expanduser(), args.fixture, args.bin, extra, args.timeout)
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.exit(2, f'{error}\n')
    print(json.dumps(observation))


if __name__ == '__main__':
    main()
