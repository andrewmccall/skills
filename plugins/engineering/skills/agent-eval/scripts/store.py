#!/usr/bin/env python3
"""What the private store holds, and what a scored review no longer needs.

usage    Per project and task: its size, whether a review of it is scored, and its bulky items (captures, session
         copies, blind packets and experiment copies), each marked removable or not. A project has piled up when it
         holds --warn-unevaluated or more tasks with no score report, or more than --warn-mb megabytes.
cleanup  Lists what scored reviews and decided experiments no longer need, with a digest of that exact list. It deletes
         only with --delete --expect DIGEST, once the owner has agreed to the list that digest names, and refuses when
         the list has changed since, a path outside the store and a symlink that leaves it.

Nothing expires by age. An item is removable only when a score report in the store cites the run it belongs to (and no
unscored review elsewhere cites it), or when the ledger holds a verdict for the experiment that made it. Records are
never listed: score reports, report.md, review.md, observations, evidence.json, proposals, probes.json, the ledger, the
session index, task TODO snapshots and history.jsonl. Standard library only. See references/schedule.md.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import sys

sys.dont_write_bytecode = True  # importing a sibling script must leave no cache in the installed skill
from pathlib import Path  # noqa: E402

SCRIPTS = Path(__file__).resolve().parent
DEFAULT_STORE = '.agent/agent-eval'  # under the home directory, as in evaluate.py
LEDGER_NAME = 'ledger.jsonl'
WARN_UNEVALUATED = 10   # tasks with no score report; a conservative default, not a published threshold
WARN_MB = 500           # megabytes (10**6 bytes) in one project's directory
TOP_LEVEL = {'cycles', 'splits'}                # store directories that hold no project
GROUPS = {'proposals', 'ablations', 'cases'}    # project directories that hold no task
SCORE_REPORT = re.compile(r'(?:.+-)?score\.json')  # what `evaluate.py score --json` writes
# What the reference adapter leaves in a run directory beside observation.json: the raw session copies, the host's
# output and the workspace and home kept for the judge. observation.json itself is a record and stays.
CAPTURES = ('workspace', 'home', 'session', 'session.jsonl', 'rollout.jsonl', 'stdout.txt', 'stderr.txt')
# Never removed, wherever they are: the review's and the store's own records.
KEEP = {'score.json', 'report.md', 'review.md', 'observation.json', 'evidence.json', 'proposal.json', 'probes.json',
        'ledger.jsonl', 'sessions.jsonl', 'history.jsonl', 'manifest.json', 'key.json', 'change.diff', 'collect.json',
        'rule.json', 'removed.txt', 'merge.json', 'rework.json', 'comparison.md', 'comparison.json', 'todo'}
LISTED = 20  # bulky items shown per task in usage


def size(path):
    """Bytes at path, by lstat: a symlink counts as itself and is never followed."""
    try:
        info = os.lstat(path)
    except OSError:
        return 0
    if not stat.S_ISDIR(info.st_mode):
        return info.st_size
    total = 0
    for current, folders, files in os.walk(path):
        for name in files + [f for f in folders if os.path.islink(os.path.join(current, f))]:
            try:
                total += os.lstat(os.path.join(current, name)).st_size
            except OSError:
                continue
    return total


def read_json(path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def sha256(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def cited(provenance):
    """The paths a provenance names: the run directory of an adapter run, the sources of a session review."""
    if not isinstance(provenance, str):
        return []
    if provenance.startswith('adapter:'):
        parts = provenance.split(':', 2)
        return [Path(parts[2])] if len(parts) == 3 and parts[2] else []
    if provenance.startswith('session-review:'):
        return [Path(part) for part in provenance[len('session-review:'):].split(',') if part]
    return []


def inside(path, other):
    return path == other or path.is_relative_to(other)


def sibling(name):
    """Import a sibling script as a module, for reading only."""
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    return __import__(name)


def decided_proposals(ledger):
    """The digests of proposals the ledger holds a verdict for, and a warning when it cannot be read."""
    try:
        entries = sibling('evaluate').read_ledger(ledger)
    except (ValueError, OSError) as error:
        return set(), f'ledger not read ({error}): no experiment copy is removable'
    return {entry['proposal_sha256'] for entry in entries if entry['type'] == 'verdict'}, None


class Store:
    """One pass over the store: score reports and their citations, observations, experiments and packets."""

    def __init__(self, root, ledger=None):
        self.root = Path(root).expanduser().resolve()
        self.ledger = Path(ledger).expanduser().resolve() if ledger else self.root / LEDGER_NAME
        self.decided, self.warning = decided_proposals(self.ledger)
        self.scored, self.reports, self.citing, self.observations = set(), [], [], []
        self.adapter_runs, self.packets, self.experiments = [], [], []
        if self.root.is_dir():
            self.walk()
        self.released = self.find_released()
        self.covered = {path.resolve() for provenance in self.scored for path in cited(provenance)}
        # Paths an unscored review still cites: one whose observation no score report at or above it cites. An adapter
        # run's own observation does not hold its captures back.
        self.needed = {path.resolve() for where, data in self.observations
                       if isinstance(data, dict) and not self.settled(where, data.get('provenance'))
                       for path in cited(data.get('provenance')) if path.resolve() != where.parent.resolve()}

    def settled(self, observation, provenance):
        """Whether a score report in the observation's directory, or a directory above it, cites its provenance."""
        return any(inside(observation.parent, directory) and provenance in cites for directory, cites in self.citing)

    def walk(self):
        for current, folders, files in os.walk(self.root):
            here = Path(current)
            if here == self.root:
                folders[:] = [f for f in folders if f not in TOP_LEVEL]
            folders.sort()
            prune = set()
            for name in files:
                if SCORE_REPORT.fullmatch(name):
                    self.reports.append(here / name)  # a task is evaluated by the name alone; citations need the contents
                    report = read_json(here / name)
                    if isinstance(report, dict) and isinstance(report.get('cases'), list):
                        cites = {case.get('provenance') for case in report['cases'] if isinstance(case, dict)}
                        self.citing.append((here, cites))
                        self.scored.update(cites)
            if 'observation.json' in files:
                data = read_json(here / 'observation.json')
                self.observations.append((here / 'observation.json', data))
                provenance = data.get('provenance') if isinstance(data, dict) else None
                if isinstance(provenance, str) and provenance.startswith('adapter:'):
                    self.adapter_runs.append(here)
                    prune.update(CAPTURES)
            if 'key.json' in files and 'packet' in folders:
                self.packets.append(here)
                prune.add('packet')
            if 'manifest.json' in files and {'base', 'agent'} <= set(folders):
                self.experiments.append(('proposer', here))
                prune.update({'base', 'agent'})
            if 'manifest.json' in files and {'rules', 'with'} <= set(folders):
                self.experiments.append(('ablation', here))
                prune.add('with')
            if here.parent.name == 'rules' and 'proposal.json' in files:
                prune.add('without')
            folders[:] = [f for f in folders if f not in prune]

    # ------------------------------------------------------------------------------------------- what may go

    def find_released(self):
        """Directories whose copies and captures a ledger verdict has released, with the reason."""
        out = []
        for kind, root in self.experiments:
            if kind == 'proposer':
                digest = sha256(root / 'proposal.json')
                if digest in self.decided:
                    out.append((root, f'proposer packet; the ledger holds a verdict for proposal {digest[:12]}'))
                continue
            arms = sorted(p for p in (root / 'rules').iterdir() if p.is_dir() and not p.is_symlink()) \
                if (root / 'rules').is_dir() else []
            done = [arm for arm in arms if sha256(arm / 'proposal.json') in self.decided]
            out += [(arm, f'ablation arm {arm.name}; the ledger holds a verdict for its proposal') for arm in done]
            if arms and len(done) == len(arms):
                out.append((root, 'ablation; the ledger holds a verdict for every arm'))
        return out

    def run_status(self, run):
        """(removable, why) for an adapter run directory's captures."""
        run = run.resolve()
        for scope, why in self.released:
            if inside(run, scope.resolve()):
                return True, why
        if any(inside(path, run) for path in self.needed):
            return False, 'an unscored review still cites this run'
        if any(inside(path, run) for path in self.covered):
            return True, 'a score report cites this run'
        return False, 'no score report cites this run'

    def items(self):
        """Every bulky item in the store, removable or not, with the reason."""
        found = []
        for run in self.adapter_runs:
            removable, why = self.run_status(run)
            for name in CAPTURES:
                if os.path.lexists(run / name):
                    found.append({'path': run / name, 'kind': 'capture', 'removable': removable, 'why': why})
        seen = {item['path'] for item in found}
        for path in sorted(self.covered):
            if path in seen or not path.is_relative_to(self.root) or not path.is_file() or path.is_symlink():
                continue
            if any(inside(path, run.resolve()) for run in self.adapter_runs):
                continue
            if path.suffix != '.jsonl' or path.name in KEEP or 'todo' in path.relative_to(self.root).parts:
                continue
            removable = path not in self.needed
            found.append({'path': path, 'kind': 'session copy', 'removable': removable,
                          'why': 'a score report cites this session copy' if removable
                          else 'an unscored review still cites this session copy'})
        for root in self.packets:
            removable, why = self.packet_status(root)
            found.append({'path': root / 'packet', 'kind': 'blind packet', 'removable': removable, 'why': why})
        released = {scope.resolve(): why for scope, why in self.released}
        for kind, root in self.experiments:
            if kind == 'proposer':
                why = released.get(root.resolve())
                for name in ('base', 'agent'):
                    found.append({'path': root / name, 'kind': 'proposer copy', 'removable': why is not None,
                                  'why': why or 'the ledger holds no verdict for this packet\'s proposal'})
                continue
            why = released.get(root.resolve())
            found.append({'path': root / 'with', 'kind': 'ablation copy', 'removable': why is not None,
                          'why': why or 'some arm of this ablation has no verdict'})
            for arm in sorted((root / 'rules').glob('*/without')):
                arm_why = released.get(arm.parent.resolve())
                found.append({'path': arm, 'kind': 'ablation copy', 'removable': arm_why is not None,
                              'why': arm_why or 'the ledger holds no verdict for this arm\'s proposal'})
        for item in found:
            item['bytes'] = size(item['path'])
            if item['path'].name in KEEP:  # a record is never removable, whatever pattern found it
                item.update(removable=False, why='a kept record')
            elif item['path'].is_symlink() and not item['path'].resolve().is_relative_to(self.root):
                item.update(removable=False, why='a symlink that leaves the store')
        return sorted(found, key=lambda item: str(item['path']))

    def packet_status(self, root):
        """A blind packet may go once unpack has copied every judged observation in it out of it, unchanged but for
        the label, and every real run it restored is scored. Its evidence copies duplicate the runs' own."""
        key = read_json(root / 'key.json')
        runs = key.get('runs') if isinstance(key, dict) else None
        if not isinstance(runs, dict) or not runs or not all(isinstance(run, dict) for run in runs.values()):
            return False, 'key.json is not readable'
        # Where unpack writes each packet id's observation, relative to its output directory, and what it writes.
        expected = {}
        for identity, run in runs.items():
            judged = read_json(root / 'packet' / identity / 'observation.json')
            if not isinstance(judged, dict):
                return False, f'packet/{identity}/observation.json is not readable'
            role = run.get('role', 'run')
            where = Path(run.get('label') or '?') if role == 'run' else Path('probes') / identity
            expected[where] = {**judged, 'label': run.get('label'), **({} if role == 'run' else {'probe': role})}
        observed = {where: data for where, data in self.observations}
        for where, data in self.observations:
            output = where.parent.parent if where.parent.parent.name != 'probes' else where.parent.parent.parent
            if inside(output, root / 'packet'):
                continue
            if all(observed.get(output / place / 'observation.json') == value for place, value in expected.items()):
                real = [value for place, value in expected.items() if place.parts[0] != 'probes']
                if all(value.get('provenance') in self.scored for value in real):
                    return True, f'unpacked into {output} and every restored run is scored'
                return False, f'unpacked into {output}, but not every restored run is scored'
        return False, 'no unpacked copy of every judged observation in it'

    # ------------------------------------------------------------------------------------------------ usage

    def usage(self, warn_unevaluated=WARN_UNEVALUATED, warn_mb=WARN_MB):
        items = self.items()
        projects, other = [], []
        entries = sorted(self.root.iterdir()) if self.root.is_dir() else []
        for entry in entries:
            if entry.is_symlink() or not entry.is_dir() or entry.name in TOP_LEVEL:
                other.append({'path': str(entry), 'bytes': size(entry)})
                continue
            tasks, groups, loose = [], [], 0
            for child in sorted(entry.iterdir()):
                if child.is_symlink() or not child.is_dir():
                    loose += size(child)
                    continue
                bulky = [item for item in items if item['path'].is_relative_to(child)]
                row = {'id': child.name, 'path': str(child), 'bytes': size(child),
                       'removable_bytes': sum(item['bytes'] for item in bulky if item['removable']),
                       'bulky': [public(item) for item in sorted(bulky, key=lambda i: -i['bytes'])[:LISTED]]}
                if child.name in GROUPS:
                    groups.append(row)
                else:
                    row['evaluated'] = any(report.is_relative_to(child) for report in self.reports)
                    tasks.append(row)
            total = loose + sum(row['bytes'] for row in tasks + groups)
            waiting = [row['id'] for row in tasks if not row['evaluated']]
            reasons = []
            if len(waiting) >= warn_unevaluated:
                reasons.append(f'{len(waiting)} tasks have no evaluation (warn at {warn_unevaluated})')
            if total > warn_mb * 10 ** 6:
                reasons.append(f'{total / 10 ** 6:.0f} MB (warn above {warn_mb:g})')
            projects.append({'id': entry.name, 'path': str(entry), 'bytes': total, 'tasks': tasks, 'groups': groups,
                             'unevaluated': waiting, 'pile_up': bool(reasons), 'reasons': reasons,
                             'removable_bytes': sum(row['removable_bytes'] for row in tasks + groups)})
        return {'schema_version': 1, 'store': str(self.root), 'ledger': str(self.ledger),
                'bytes': sum(p['bytes'] for p in projects) + sum(o['bytes'] for o in other),
                'thresholds': {'unevaluated': warn_unevaluated, 'megabytes': warn_mb},
                'piled_up': [p['id'] for p in projects if p['pile_up']], 'projects': projects, 'other': other,
                **({'warning': self.warning} if self.warning else {})}


def public(item):
    return {**item, 'path': str(item['path'])}


# ---------------------------------------------------------------------------------------------------- cleanup

def scope(store, project=None, task=None):
    """The directory cleanup is limited to: the store, a project in it, or a task. Refuses anything outside it."""
    given = Path(task or project or '').expanduser()
    if not task and not project:
        return store
    path = given if given.is_absolute() else store / given
    if '..' in given.parts or not path.resolve().is_relative_to(store) or path.resolve() == store:
        raise ValueError(f'{path} is not a project or task directory inside the store {store}')
    if path.is_symlink():
        raise ValueError(f'{path} is a symlink; cleanup follows none')
    return path.resolve()


def remove(path, store):
    """Delete one item. Refuses a path outside the store, one under a symlinked directory, and a symlink that leaves
    the store; a symlink inside the store is removed as a link, never followed."""
    path = Path(path)
    if not path.is_absolute() or '..' in path.parts or not path.is_relative_to(store) or path == store:
        raise ValueError(f'{path} is outside the store {store}')
    for parent in path.relative_to(store).parents:
        if parent != Path('.') and (store / parent).is_symlink():
            raise ValueError(f'{path} is under the symlink {store / parent}')
    if path.name in KEEP:
        raise ValueError(f'{path} is a kept record')
    if path.is_symlink():
        if not path.resolve().is_relative_to(store):
            raise ValueError(f'{path} is a symlink that leaves the store')
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def listing_digest(items):
    """SHA-256 of the exact list: each item's path and size, sorted. What the owner agreed to is what --expect names."""
    lines = sorted(f"{item['path']}\t{item['bytes']}\n" for item in items)
    return hashlib.sha256(''.join(lines).encode()).hexdigest()


def cleanup(root, ledger=None, project=None, task=None, delete=False, expect=None):
    store = Store(root, ledger)
    limit = scope(store.root, project, task)
    listed = [item for item in store.items() if item['removable'] and inside(item['path'], limit)]
    digest = listing_digest(listed)
    if delete and not expect:
        raise ValueError('--delete needs --expect DIGEST: the digest of the list the owner agreed to')
    if delete and expect != digest:
        raise ValueError(f'The list has changed since the owner saw it (now {digest}, expected {expect}); nothing was '
                         'deleted. List it again and ask the owner again.')
    result = {'schema_version': 1, 'store': str(store.root), 'scope': str(limit), 'deleted': delete, 'digest': digest,
              'items': [public(item) for item in listed], 'bytes': sum(item['bytes'] for item in listed),
              'refused': [], **({'warning': store.warning} if store.warning else {})}
    if delete:
        for item in listed:
            try:
                remove(item['path'], store.root)
            except (ValueError, OSError) as error:
                result['refused'].append({'path': str(item['path']), 'why': str(error)})
    return result


# ---------------------------------------------------------------------------------------------------- output

def megabytes(value):
    return f'{value / 10 ** 6:.1f} MB'


def usage_text(report):
    lines = [f"Store {report['store']}: {megabytes(report['bytes'])}. Nothing expires; a project piles up at "
             f"{report['thresholds']['unevaluated']} unevaluated tasks or above {report['thresholds']['megabytes']:g} MB."]
    for project in report['projects']:
        lines += ['', f"{project['id']}: {megabytes(project['bytes'])}, {len(project['tasks'])} tasks, "
                      f"{len(project['unevaluated'])} unevaluated, {megabytes(project['removable_bytes'])} removable"
                      + (f"; piled up: {'; '.join(project['reasons'])}" if project['pile_up'] else '')]
        for row in project['tasks'] + project['groups']:
            state = ('evaluated' if row['evaluated'] else 'not evaluated') if 'evaluated' in row else 'group'
            lines.append(f"  {row['id']}: {megabytes(row['bytes'])}, {state}"
                         + (f", {megabytes(row['removable_bytes'])} removable" if row['removable_bytes'] else ''))
            for item in row['bulky']:
                lines.append(f"    {item['kind']}: {item['path']} ({megabytes(item['bytes'])})"
                             f"{' removable' if item['removable'] else ''}")
    if report['piled_up']:
        lines += ['', 'Suggest an agent-eval review of the unevaluated tasks to the owner. After it, `store.py cleanup` '
                      'lists what the review no longer needs, with a digest; delete it only with '
                      '--delete --expect <digest> once they agree to that list.']
    if report.get('warning'):
        lines += ['', f"Warning: {report['warning']}"]
    return '\n'.join(lines) + '\n'


def cleanup_text(result):
    verb = 'Deleted' if result['deleted'] else 'Would remove'
    lines = [f"{verb} {len(result['items']) - len(result['refused'])} item(s), {megabytes(result['bytes'])}, "
             f"within {result['scope']}:"]
    lines += [f"- {item['path']} ({item['kind']}, {megabytes(item['bytes'])}): {item['why']}" for item in result['items']]
    lines += [f"Refused {item['path']}: {item['why']}" for item in result['refused']]
    if not result['deleted']:
        lines.append(f"Digest {result['digest']}. Nothing was deleted. Show this list to the owner; once they agree, "
                     f"run again with --delete --expect {result['digest']}.")
    lines.append('Kept: score reports, report.md, review.md, observations, evidence.json, proposals, probes.json, the '
                 'ledger, the session index, TODO snapshots and history.jsonl.')
    if result.get('warning'):
        lines.append(f"Warning: {result['warning']}")
    return '\n'.join(lines) + '\n'


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--profile', help="Bundle or project specifics: a path, a sibling skill's name, or 'none'")
    parser.add_argument('--store', type=Path, help="Defaults to the profile's store, else ~/.agent/agent-eval")
    parser.add_argument('--ledger', type=Path, help='Experiment ledger; default <store>/ledger.jsonl')
    commands = parser.add_subparsers(dest='command', required=True)
    usage = commands.add_parser('usage', help='Size, evaluation and bulky items per project and task; reads only')
    usage.add_argument('--warn-unevaluated', type=int, default=WARN_UNEVALUATED, metavar='N',
                       help=f'A project piles up at N tasks with no score report (default {WARN_UNEVALUATED})')
    usage.add_argument('--warn-mb', type=float, default=WARN_MB, metavar='MB',
                       help=f'A project piles up above MB megabytes (default {WARN_MB})')
    usage.add_argument('--json', action='store_true')
    clean = commands.add_parser('cleanup', help='List what scored reviews no longer need; delete only with --delete --expect')
    clean.add_argument('--project', help='Limit to one project directory of the store')
    clean.add_argument('--task', help='Limit to one task: <project-id>/<task-id>, or its path inside the store')
    clean.add_argument('--delete', action='store_true', help='Delete the listed items; only once the owner has agreed')
    clean.add_argument('--expect', metavar='DIGEST', help='Required with --delete: the digest of the list the owner agreed to')
    clean.add_argument('--json', action='store_true')
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.store:
            root = args.store
        else:
            root = sibling('evaluate').load_profile(args.profile).get('store') or Path.home() / DEFAULT_STORE
        if args.command == 'usage':
            if args.warn_unevaluated < 1 or args.warn_mb <= 0:
                raise ValueError('--warn-unevaluated and --warn-mb take positive numbers')
            report = Store(root, args.ledger).usage(args.warn_unevaluated, args.warn_mb)
            sys.stdout.write(json.dumps(report, indent=1) + '\n' if args.json else usage_text(report))
            return 0
        if args.expect and not args.delete:
            raise ValueError('--expect goes with --delete')
        result = cleanup(root, args.ledger, args.project, args.task, args.delete, args.expect)
    except (ValueError, OSError) as error:
        parser.exit(2, f'{error}\n')
    sys.stdout.write(json.dumps(result, indent=1) + '\n' if args.json else cleanup_text(result))
    return 1 if result['refused'] else 0


if __name__ == '__main__':
    sys.exit(main())
