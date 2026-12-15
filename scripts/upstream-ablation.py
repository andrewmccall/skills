#!/usr/bin/env python3
"""Add the behavioural-check section to the upstream-watch PR body: the external skills a lock move touched and the
local ablation that tests whether each still earns its place.

Reads two lock files and runs nothing else: no agent, no model, no network. GitHub Actions holds no model
credentials here and this repository is public, so the ablation itself runs on the owner's machine against the
private store. The comparison and the commands come from agent-eval's cycle.py, so the weekly cycle and this PR
body describe the same procedure.
"""
import argparse
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CYCLE = ROOT / 'skills/engineering/agent-eval/scripts/cycle.py'
LOCK = ROOT / 'skills/engineering/auto-drew-setup/upstreams.lock.json'
BODY_LIMIT = 65000  # GitHub refuses a PR body over 65,536 characters


def load_cycle():
    spec = importlib.util.spec_from_file_location('agent_eval_cycle', CYCLE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def section(base, lock, room=BODY_LIMIT):
    """The section, at most `room` characters: in full when it fits, else the skill names alone, else a pointer."""
    cycle = load_cycle()
    changes = cycle.lock_changes(base, lock)
    head = ('\n## Behavioural check, to run locally\n\n'
            'This job runs no agent and calls no model. A changed skill text is a hypothesis about behaviour: '
            'before merging, or soon after, test the skills below against the harness without them.\n\n')
    tail = ('\nThe weekly cycle lists the same skills and writes the draft proposal for each under its cycle '
            'directory in your private store: `python3 <installed agent-eval>/scripts/cycle.py --profile auto-drew '
            'weekly --lock <checkout>/skills/engineering/auto-drew-setup/upstreams.lock.json`.\n') if changes else ''
    full = head + cycle.ablation_markdown(changes, '<installed agent-eval>/scripts', '<cycle directory>') + tail
    if len(full) <= room:
        return full
    names = head + 'Touched: ' + ', '.join(f"`{c['skill']}` ({c['change']})" for c in changes) + '.\n' + tail
    if len(names) <= room:
        return names
    pointer = '\n## Behavioural check\n\nRun the weekly cycle locally with --lock to list the touched skills.\n'
    return pointer if len(pointer) <= room else ''


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--base', required=True, help="The lock before the move, such as main's")
    parser.add_argument('--lock', default=str(LOCK), help='The lock after the move (default: the repository lock)')
    parser.add_argument('--body', help="Append to this PR body, keeping it under GitHub's limit; default: print")
    args = parser.parse_args(argv)
    try:
        base, lock = (json.loads(Path(path).read_text()) for path in (args.base, args.lock))
        existing = Path(args.body).read_text() if args.body and Path(args.body).exists() else ''
    except (OSError, ValueError) as error:
        parser.exit(2, f'{error}\n')
    text = section(base, lock, BODY_LIMIT - len(existing))
    if args.body:
        with open(args.body, 'a') as stream:
            stream.write(text)
    else:
        sys.stdout.write(text)


if __name__ == '__main__':
    main()
