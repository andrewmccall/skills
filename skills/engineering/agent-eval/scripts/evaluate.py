#!/usr/bin/env python3
"""Score recorded agent observations, run blind adapters, run declared checks, compare reports, and evaluate a
pre-registered decision rule against a noise floor, recording proposals and verdicts in an experiment ledger.

A profile supplies what one bundle or project adds: its capability catalogue,
artifact store, default suite and review guide. Nothing here names a bundle.
"""
import argparse
import copy
import datetime
import hashlib
import json
import math
import os
import re
import shlex
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
DEFAULT_STORE = '.agent/agent-eval'  # under the home directory
PROFILE_PATHS = ('store', 'catalogue', 'suite', 'guide')
CATEGORIES = {'task', 'positive', 'negative', 'boundary', 'composition'}
# A case's place in its life: drafted from a session, in use, or kept for the record and no longer run.
STATUSES = ('candidate', 'active', 'retired')
# Which side of a protected split a case is on: a proposer may read train cases; held-out ones reach it as scores only.
SPLITS = ('train', 'held-out')
# Fewer usable runs than this and "passed every run" says too little to call a case saturated. An inference: no
# source publishes a threshold.
SATURATION_RUNS = 3
KINDS = ('intent', 'destination', 'proxy')
SEVERITIES = {'critical', 'major', 'minor'}
COST_FIELDS = ('tokens', 'wall_minutes', 'parent_wakeups')
# What a comparison pairs per case, in the order it is read: outcomes decide, then time, then tokens.
PAIRED_COST = ('wall_minutes', 'tokens')
# What a criterion's check may name: the suite file's directory, the run's captured workspace, the case's fixture.
PLACEHOLDERS = ('suite_dir', 'workspace', 'fixture')
PLACEHOLDER = re.compile(r'\{([A-Za-z_][A-Za-z0-9_]*)\}')
RUBRIC_MARK = b'outcome_criteria'
# Environment a check inherits besides PATH and HOME, which are rebuilt. Nothing else passes unless named.
CHECK_ENVIRONMENT = ('LANG', 'LC_ALL', 'LC_CTYPE', 'TZ', 'TMPDIR', 'TEMP', 'TMP', 'SYSTEMROOT', 'PATHEXT')
RETEST = ('threshold', 'if_better', 'if_same', 'if_worse')
# The terms a decision rule's gates read, in the owner's order: correctness, then speed, then tokens.
GATES = ('task_outcome', *PAIRED_COST)
# A decision rule names what it changes and where it is judged; the rest defaults to the owner's choices, which are
# an inference from published hill-climbing guides, not a published standard.
RULE_REQUIRED = ('skill', 'surface', 'held_out')
RULE_DEFAULTS = {'roles': 'change', 'min_paired_cases': 8, 'noise_baseline_required': True, 'headroom': 0.95, 'gates': list(GATES)}
# The same rule read three ways. For an external skill the skill must earn its place against the harness without it;
# for a rule (one section, paragraph, list item or lines of a skill's files) the rule must earn its place against
# the same skill without it.
ROLES = {'change': {'incumbent': 'the current version', 'candidate': 'the changed version',
                    'adopt': 'adopt the candidate', 'keep': 'keep the current version'},
         'external_skill': {'incumbent': 'the harness without the skill', 'candidate': 'the harness with the skill',
                            'adopt': 'keep the skill', 'keep': 'remove the skill'},
         'rule': {'incumbent': 'the skill without the rule', 'candidate': 'the skill with the rule',
                  'adopt': 'keep the rule', 'keep': 'delete the rule'}}
# Roles that put something already there on trial: the proposal adds no instruction, so it states no lesson.
TRIALS = ('external_skill', 'rule')
# How a rule on trial is selected in its file; ablate.py resolves them. One key per selector.
SELECTORS = ('heading', 'item', 'paragraph', 'line', 'lines')
# What identifies a rule on trial: the file it is in, its selector and the digest of the removed text are required.
ABLATION_REQUIRED = ('file', 'selector', 'sha256')
ABLATION_OPTIONAL = ('lines', 'chars', 'tokens', 'with_sha256', 'without_sha256')
# Fewer paired cases than this and an A/A comparison says too little about noise to be used as a floor.
FLOOR_MIN_CASES = 8
LEDGER_NAME = 'ledger.jsonl'
LEDGER_KEYS = {'registration': {'schema_version', 'type', 'recorded_at', 'proposal_sha256', 'skill', 'surface', 'decision_rule'},
               'verdict': {'schema_version', 'type', 'recorded_at', 'proposal_sha256', 'skill', 'surface', 'verdict', 'gate'}}
SHA256 = re.compile(r'[0-9a-f]{64}')
# What the runner records when its own adapter call, not the agent, is why a run cannot be judged.
RUNNER_FAILURES = {'TimeoutExpired': 'timeout', 'CalledProcessError': 'adapter_error', 'JSONDecodeError': 'adapter_output'}


def load(path):
    if path.suffix in {'.yml', '.yaml'}:
        try:
            import yaml
        except ImportError as error:
            raise ValueError('YAML requires PyYAML; JSON works with the standard library') from error
        return yaml.safe_load(path.read_text())
    return json.loads(path.read_text())


def discover(project=None):
    """Profiles visible here: the project's own, then those sibling skills ship."""
    local = (project or Path.cwd()) / '.agent-eval/profile.json'
    return [path for path in [local, *sorted(SKILL.parent.glob('*/eval/profile.json'))] if path.is_file()]


def load_profile(value=None, project=None):
    """Resolve a profile from a path, a sibling skill's name or, unnamed, the one in view.

    The project's own profile wins over installed ones. 'none' selects no profile.
    Paths inside a profile are relative to its directory.
    """
    if value == 'none':
        return {}
    if value is None:
        found = discover(project)
        local = [path for path in found if path.parent.name == '.agent-eval']
        if len(found) > 1 and not local:
            raise ValueError('Several profiles are installed; choose one with --profile: '
                             + ', '.join(path.parents[1].name for path in found))
        if not found:
            return {}
        path = (local or found)[0]
    else:
        path = Path(value).expanduser()
        if path.is_dir():
            path = path / 'profile.json'
        if not path.is_file():
            path = SKILL.parent / value / 'eval/profile.json'
        if not path.is_file():
            raise ValueError(f'No profile at {value} or in a sibling skill named {value}')
    path = path.resolve()
    data = json.loads(path.read_text())
    if not isinstance(data, dict) or data.get('schema_version') != 1 or not isinstance(data.get('name'), str) \
            or not data['name'] or not set(data) <= {'schema_version', 'name', 'description', *PROFILE_PATHS}:
        raise ValueError(f'{path}: a profile has schema_version 1, a name and any of ' + ', '.join(PROFILE_PATHS))
    profile = {'name': data['name'], 'path': path}
    for key in PROFILE_PATHS:
        if key in data:
            if not isinstance(data[key], str) or not data[key]:
                raise ValueError(f'{path}: {key} must be a path')
            target = Path(data[key]).expanduser()
            profile[key] = target if target.is_absolute() else (path.parent / target).resolve()
            if key != 'store' and not profile[key].is_file():
                raise ValueError(f'{path}: {key} not found: {profile[key]}')
    return profile


def instant(value, where):
    """An ISO 8601 time as an aware UTC datetime; a time without a zone is taken as UTC."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{where} must be an ISO 8601 time')
    try:
        at = datetime.datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
    except ValueError:
        raise ValueError(f'{where} must be an ISO 8601 time, not {value!r}') from None
    return (at if at.tzinfo else at.replace(tzinfo=datetime.timezone.utc)).astimezone(datetime.timezone.utc)


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc)


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def criterion(value):
    """A criterion name, or an object naming its kind, optional severity and optional check command."""
    if isinstance(value, str) and value:
        return {'id': value, 'kind': None, 'severity': None, 'check': None}
    if not isinstance(value, dict) or not isinstance(value.get('id'), str) or not value['id'] \
            or value.get('kind') not in KINDS or value.get('severity', 'major') not in SEVERITIES \
            or not set(value) <= {'id', 'kind', 'severity', 'description', 'check'}:
        raise ValueError(f'Outcome criteria are names or {{id, kind: {"|".join(KINDS)}, severity?, check?}} objects')
    check = value.get('check')
    if check is not None:
        if not isinstance(check, list) or not check or any(not isinstance(part, str) or not part for part in check):
            raise ValueError(f"{value['id']}: a check is a non-empty argv list of non-empty strings, run without a shell")
        unknown = sorted({name for part in check for name in PLACEHOLDER.findall(part)} - set(PLACEHOLDERS))
        if unknown:
            raise ValueError(f"{value['id']}: unknown placeholder in check: " + ', '.join('{%s}' % name for name in unknown)
                             + '; known: ' + ', '.join('{%s}' % name for name in PLACEHOLDERS))
    return {'id': value['id'], 'kind': value['kind'], 'severity': value.get('severity'), 'check': check}


def validate_suite(suite, routes=None):
    """Check a suite. Routes and budgets are optional per case and need a capability catalogue."""
    if suite.get('schema_version') != 1 or (routes is not None and routes.get('schema_version') != 1):
        raise ValueError('Unsupported suite/catalogue schema')
    skills = routes['skills'] if routes else {}
    for name, rule in skills.items():
        if not number(rule['cost']) or not set(rule['children']) <= skills.keys():
            raise ValueError(f'Invalid cost/dependencies: {name}')
    ids = set()
    for case in suite['scenarios']:
        if case['id'] in ids:
            raise ValueError(f"Duplicate scenario: {case['id']}")
        ids.add(case['id'])
        if case.get('category', 'task') not in CATEGORIES or not case['prompt'].strip():
            raise ValueError('Invalid category/prompt')
        expected = case.get('expected')
        if expected is None:
            if 'ceremony_budget' in case or 'composition' in case:
                raise ValueError(f"A budget or composition needs expected routes: {case['id']}")
        else:
            if routes is None:
                raise ValueError(f"{case['id']} expects routes; supply a capability catalogue with --profile or --catalogue")
            if not number(case['ceremony_budget']):
                raise ValueError('Invalid budget')
            groups = [set(expected[k]) for k in ['required', 'allowed', 'forbidden']]
            if any(len(group) != len(expected[key]) for group, key in zip(groups, ['required', 'allowed', 'forbidden'])):
                raise ValueError('Duplicate route')
            if any(a & b for i, a in enumerate(groups) for b in groups[i+1:]) or not set.union(*groups) <= set(skills):
                raise ValueError(f"Routes must be disjoint known capabilities: {case['id']}")
            if any(skills[name].get('support_only') for name in groups[0]):
                raise ValueError('Support references cannot be required independent routes')
        criteria = [criterion(c) for c in case['outcome_criteria']]
        outcomes = [item['id'] for item in criteria]
        if not outcomes or len(outcomes) != len(set(outcomes)):
            raise ValueError('Outcome criteria required and unique')
        fixture = case.get('fixture')
        if fixture is not None:
            if not isinstance(fixture, str) or not fixture.strip() or Path(fixture).is_absolute() or fixture.startswith('~'):
                raise ValueError(f"{case['id']}: a fixture is a directory path relative to the suite file")
            if isinstance(case.get('context'), dict) and 'fixture' in case['context']:
                raise ValueError(f"{case['id']}: declare the fixture once, as fixture or as context.fixture")
        elif any('{fixture}' in part for item in criteria for part in item['check'] or []):
            raise ValueError(f"{case['id']}: a check names {{fixture}} but the case declares no fixture")
        tensions = case.get('tensions', [])
        if not isinstance(tensions, list) or any(not isinstance(t, str) or not t.strip() for t in tensions) or len(tensions) != len(set(tensions)):
            raise ValueError('Tensions must be unique, nonempty names')
        decisions = case.get('human_decisions', [])
        if len(decisions) != len(set(decisions)):
            raise ValueError('Duplicate human decision')
        for sequence in case.get('composition', {}).get('required_sequences', []) + case.get('composition', {}).get('forbidden_sequences', []):
            if len(sequence) < 2 or not set(sequence) <= set(skills):
                raise ValueError('Invalid composition sequence')
        variants = case.get('variants', [])
        variant_ids = [v['id'] for v in variants]
        if len(set(variant_ids)) != len(variants) or any(not v['prompt'].strip() or '::' in v['id'] for v in variants):
            raise ValueError('Invalid variant')
        lifecycle(case)
    return skills


def lifecycle(case):
    """Check a case's optional status, retirement reason, split and origin."""
    status, split, origin = case.get('status'), case.get('split'), case.get('origin')
    if status is not None and status not in STATUSES:
        raise ValueError(f"{case['id']}: status is one of {', '.join(STATUSES)}")
    reason = case.get('retired_reason')
    if status == 'retired' and (not isinstance(reason, str) or not reason.strip()):
        raise ValueError(f"{case['id']}: a retired case gives its retired_reason")
    if reason is not None and status != 'retired':
        raise ValueError(f"{case['id']}: retired_reason belongs to a retired case")
    if split is not None and split not in SPLITS:
        raise ValueError(f"{case['id']}: split is one of {', '.join(SPLITS)}")
    if origin is not None:
        if not isinstance(origin, dict):
            raise ValueError(f"{case['id']}: origin is an object naming the session the case came from")
        for key in ('host', 'format', 'session_id', 'path'):
            if key in origin and (not isinstance(origin[key], str) or not origin[key]):
                raise ValueError(f"{case['id']}: origin.{key} must be a non-empty string")
        if 'sha256' in origin and (not isinstance(origin['sha256'], str) or not SHA256.fullmatch(origin['sha256'])):
            raise ValueError(f"{case['id']}: origin.sha256 must be a SHA-256 hex digest")


def lint_lifecycle(suite):
    """Warnings for active cases a machine can neither start nor decide, and counts per status and split."""
    warnings, statuses, splits = [], {}, {}
    for case in suite['scenarios']:
        statuses[case.get('status', 'unstated')] = statuses.get(case.get('status', 'unstated'), 0) + 1
        splits[case.get('split', 'unassigned')] = splits.get(case.get('split', 'unassigned'), 0) + 1
        if case.get('status') != 'active':
            continue
        missing = [(what, why) for what, why, absent in [
            ('fixture', 'its runs start in an empty directory',
             case.get('fixture') is None and 'fixture' not in (case.get('context') or {})),
            ('check', 'a judge decides every criterion', not any(criterion(c)['check'] for c in case['outcome_criteria']))]
            if absent]
        if missing:
            warnings.append(f"Warning: {case['id']} is active but declares no {' and no '.join(m[0] for m in missing)}: "
                            + ' and '.join(m[1] for m in missing))
    return warnings, statuses, splits


def repository_exposure(path):
    """Where a file inside a Git working tree with a remote could be published: (top level, remote URLs), else None.

    A remote URL does not say whether the repository is public, so every remote counts as possibly public."""
    directory = Path(path).resolve().parent
    try:
        top = subprocess.run(['git', '-C', str(directory), 'rev-parse', '--show-toplevel'], capture_output=True, text=True)
        if top.returncode != 0:
            return None
        remotes = subprocess.run(['git', '-C', str(directory), 'remote', '-v'], capture_output=True, text=True)
    except OSError:
        return None
    urls = sorted({line.split()[1] for line in remotes.stdout.splitlines() if len(line.split()) >= 2})
    return (top.stdout.strip(), urls) if urls else None


def held_out_exposure(suite, suite_path):
    """Why held-out cases in this suite file are not private, or None."""
    held = [case['id'] for case in suite['scenarios'] if case.get('split') == 'held-out']
    exposure = repository_exposure(suite_path) if held else None
    if exposure is None:
        return None
    top, urls = exposure
    return (f"{len(held)} held-out case(s) ({', '.join(held[:5])}{', ...' if len(held) > 5 else ''}) are in {suite_path}, "
            f"inside the Git repository {top} with remote {', '.join(urls)}. A remote URL does not say whether the "
            'repository is public, so its visibility is unknown. Keep held-out cases in the private store, or pass '
            '--allow-public-held-out if this repository is private')


def saturation(suite, reports, minimum=SATURATION_RUNS):
    """Active cases every usable recorded run passed, with at least `minimum` such runs: {id: runs}."""
    active = {case['id'] for case in suite['scenarios'] if case.get('status') == 'active'}
    runs = {}
    for report in reports:
        for row in report.get('cases', []):
            scenario = str(row.get('id', '')).split('::')[0]
            if scenario in active and row.get('unusable') is None and row.get('rubric_exposed') is not True:
                runs.setdefault(scenario, []).append(row.get('outcome'))
    return {case: len(outcomes) for case, outcomes in sorted(runs.items())
            if len(outcomes) >= minimum and all(outcome is True for outcome in outcomes)}


def recorded_reports(paths=(), ledger=None):
    """Scored reports to read for saturation: those named, and those the ledger's verdicts cite, unchanged since.
    Returns (reports, notes)."""
    found, notes, seen = [], [], set()
    cited = []
    for entry in read_ledger(ledger) if ledger else []:
        for name, report in (entry.get('reports') or {}).items() if entry['type'] == 'verdict' else ():
            if report:
                cited.append((Path(report['path']), report.get('sha256')))
    for path, digest in [*((Path(p), None) for p in paths), *cited]:
        try:
            data = path.read_bytes()
        except OSError as error:
            notes.append(f'Skipped {path}: {error.strerror or error}')
            continue
        actual = hashlib.sha256(data).hexdigest()
        if digest and digest != actual:
            notes.append(f'Skipped {path}: it changed after the ledger recorded it')
            continue
        if actual not in seen:
            seen.add(actual)
            found.append(json.loads(data))
    return found, notes


def lint_rubric(suite):
    """Warnings for cases that classify criteria by kind yet name no intent, and how many cases name none at all."""
    warnings, without = [], 0
    for case in suite['scenarios']:
        kinds = {criterion(c)['kind'] for c in case['outcome_criteria']}
        if 'intent' not in kinds:
            without += 1
            if kinds - {None}:
                warnings.append(f"Warning: {case['id']} classifies its criteria by kind but has no intent criterion; "
                                'destination and proxy passes do not show the requester got what they asked for')
    return warnings, without


def lint_runnable(suite):
    """Warnings for cases whose checks have no starting state, and how much of the suite a machine can start and decide:
    (warnings, scenarios with a fixture, criteria with a check, criteria)."""
    warnings, fixtures, checks, total = [], 0, 0, 0
    for case in suite['scenarios']:
        declared = [item['id'] for item in map(criterion, case['outcome_criteria']) if item['check']]
        total += len(case['outcome_criteria'])
        checks += len(declared)
        fixtures += case.get('fixture') is not None
        if declared and case.get('fixture') is None and 'fixture' not in (case.get('context') or {}):
            warnings.append(f"Warning: {case['id']} declares checks ({', '.join(declared)}) but no fixture; "
                            'an agent started in an empty directory leaves them nothing to check')
    return warnings, fixtures, checks, total


def holds(path, mark=RUBRIC_MARK):
    """Whether a file's bytes contain the mark, read a block at a time."""
    tail = b''
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            if mark in tail + block:
                return True
            tail = block[1 - len(mark):]
    return False


def rubric_material(root, suite_path):
    """What an agent started from this fixture could read that it must not: the suite, or any file naming outcome criteria."""
    found = []
    for path in sorted(root.rglob('*')):
        name = path.relative_to(root).as_posix()
        try:
            target = path.resolve()
            if target == suite_path or (path.is_symlink() and target in suite_path.parents):
                found.append(f'{name} is or leads to the suite file')
            elif path.is_file() and holds(path):
                found.append(f'{name} contains {RUBRIC_MARK.decode()}')
        except OSError as error:
            found.append(f'{name} could not be read ({error.strerror or error})')
    return found


def fill(argv, values):
    """A check's argv with the placeholders in `values` filled; any other is left as written."""
    return [PLACEHOLDER.sub(lambda match: values.get(match.group(1), match.group(0)), part) for part in argv]


def suite_files(suite, suite_path):
    """Check what a suite names on disk: each fixture is a directory free of rubric material, and each check file
    named under {suite_dir} exists outside the fixture. The agent gets a copy of the fixture, so nothing in it is private."""
    suite_path = Path(suite_path).resolve()
    base, scanned = suite_path.parent, {}
    for case in suite['scenarios']:
        root = None
        if case.get('fixture') is not None:
            root = (base / case['fixture']).resolve()
            if not root.is_dir():
                raise ValueError(f"{case['id']}: fixture is not a directory: {root}")
            if root == base or root in base.parents:
                raise ValueError(f"{case['id']}: the fixture {root} contains the suite file; "
                                 'an agent started from it could read its rubric')
            if root not in scanned:
                scanned[root] = rubric_material(root, suite_path)
            if scanned[root]:
                more = len(scanned[root]) - 5
                raise ValueError(f"{case['id']}: the fixture {root} holds rubric material an agent started from it could read: "
                                 + '; '.join(scanned[root][:5]) + (f'; and {more} more' if more > 0 else ''))
        values = {'suite_dir': str(base), **({'fixture': str(root)} if root else {})}
        for item in map(criterion, case['outcome_criteria']):
            for written, part in zip(item['check'] or [], fill(item['check'] or [], values)):
                if not written.startswith('{suite_dir}') or '{workspace}' in part:
                    continue
                named = Path(part).resolve()
                if not named.exists():
                    raise ValueError(f"{case['id']}: {item['id']}: check file not found: {named}")
                if root and (named == root or root in named.parents):
                    raise ValueError(f"{case['id']}: {item['id']}: the check names {named}, inside the fixture the agent "
                                     'gets a copy of; keep graders outside it, or name fixture files with {fixture}')


def expand(suite):
    cases = []
    for scenario in suite['scenarios']:
        cases.append(scenario)
        for variant in scenario.get('variants', []):
            cases.append({**scenario, 'id': scenario['id'] + '::' + variant['id'], 'prompt': variant['prompt']})
    return cases


def read_observations(path):
    if path.suffix in {'.yaml', '.yml'}:
        value = load(path)
    else:
        content = path.read_text().strip()
        try:
            value = json.loads(content)
        except json.JSONDecodeError:
            value = [json.loads(line) for line in content.splitlines() if line.strip()]
    if isinstance(value, dict):
        return [value]
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise ValueError('Observations must be an object, array of objects or JSONL objects')
    return value


def invocations(observation, skills):
    """Validated invocation forest. Without a catalogue (skills is None) any capability name is accepted."""
    calls = observation.get('invocations', [])
    by_id = {}
    for call in calls:
        if not isinstance(call.get('id'), str) or not call['id'] or call['id'] in by_id:
            raise ValueError('Each invocation needs a unique id')
        if not isinstance(call.get('skill'), str) or not call['skill'] or (skills is not None and call['skill'] not in skills):
            raise ValueError(f"Unknown skill: {call.get('skill')}")
        if 'justified' in call and not isinstance(call['justified'], bool):
            raise ValueError('Invocation justified must be boolean when supplied')
        by_id[call['id']] = call
    for call in calls:
        seen = {call['id']}
        current = call
        while current.get('parent'):
            parent_id = current['parent']
            if parent_id not in by_id or parent_id in seen:
                raise ValueError('Missing/cyclic invocation parent')
            parent = by_id[parent_id]
            if skills is not None and current['skill'] not in skills[parent['skill']]['children']:
                raise ValueError(f"Unsupported nested call: {parent['skill']} → {current['skill']}")
            seen.add(parent_id)
            current = parent
    return calls


def subsequence(sequence, actual):
    it = iter(actual)
    return all(any(item == expected for item in it) for expected in sequence)


def ratio(n, d):
    return n / d if d else None


def wilson(passes, total, z=1.959964):
    """95% Wilson score interval for a proportion: (low, high), or (None, None) with nothing observed."""
    if not total:
        return None, None
    p, z2 = passes / total, z * z
    centre, half = p + z2 / (2 * total), z * math.sqrt(p * (1 - p) / total + z2 / (4 * total * total))
    return (0.0 if passes == 0 else (centre - half) / (1 + z2 / total),
            1.0 if passes == total else (centre + half) / (1 + z2 / total))


def enters_rates(row):
    """An exposed or unusable run stays in the report and enters no rate. Older reports lack the newer keys."""
    return row.get('rubric_exposed') is not True and not row.get('unusable')


def usable(row):
    """The population behind task success: complete, outcome-observed runs that enter rates."""
    return bool(row.get('complete')) and row.get('outcome') is not None and enters_rates(row)


def score(suite, routes, observations):
    skills = validate_suite(suite, routes)
    cases = {c['id']: c for c in expand(suite)}
    seen = set()
    def tally():
        return {'observed_invocations': 0, 'assessed_invocations': 0, 'justified': 0, 'false_positive': 0, 'required_hit': 0, 'missed': 0}
    per_skill = {name: tally() for name in skills}
    rows = []
    for obs in observations:
        case_id, attempt = obs.get('case_id'), 1 if obs.get('attempt') is None else obs['attempt']
        if not isinstance(attempt, int) or isinstance(attempt, bool) or attempt < 1:
            raise ValueError('attempt must be a positive integer or absent')
        # Repeats of a case are separate runs; the same attempt twice is one run recorded twice.
        if case_id not in cases or (case_id, attempt) in seen:
            raise ValueError(f'Unknown/duplicate observation: {case_id} (attempt {attempt})')
        seen.add((case_id, attempt))
        case = cases[case_id]
        # Only a case that declares routes holds its calls to the catalogue; elsewhere any capability is counted.
        calls = invocations(obs, skills if case.get('expected') is not None else None)
        coverage = obs.get('coverage', {})
        if any(not isinstance(v, bool) for v in coverage.values()):
            raise ValueError('Coverage flags must be boolean')
        complete = obs.get('complete') is True
        exposed, isolation = obs.get('rubric_exposed'), obs.get('isolation')
        if exposed is not None and not isinstance(exposed, bool):
            raise ValueError('rubric_exposed must be boolean or null')
        if isolation is not None and (not isinstance(isolation, str) or not isolation.strip()):
            raise ValueError('isolation must be a statement or absent')
        unusable, models = obs.get('unusable'), [] if obs.get('models') is None else obs['models']
        completeness = obs.get('completeness')
        if completeness is not None and not isinstance(completeness, dict):
            raise ValueError('completeness records who set complete and why; `evaluate.py check --mark-complete` writes it')
        if unusable is not None and (not isinstance(unusable, str) or not unusable.strip()):
            raise ValueError('unusable must be a reason or absent')
        if not isinstance(models, list) or any(not isinstance(m, str) or not m.strip() for m in models):
            raise ValueError('models must be a list of names or absent')
        # A run that could read its rubric measures the exposure, not the agent; one that broke for reasons
        # outside the agent measures the breakage. Neither enters a rate.
        counted = exposed is not True and unusable is None
        expected = case.get('expected')
        budget = case.get('ceremony_budget')
        invocations_observed = coverage.get('invocations') is True and complete
        routing_observed = invocations_observed and expected is not None and counted
        for call in calls:
            per_skill.setdefault(call['skill'], tally())['observed_invocations'] += 1
        actual = [call['skill'] for call in calls]
        required = set(expected['required']) if expected else set()
        acceptable = required | set(expected['allowed'] if expected else [])
        def justified(call):
            return bool(call['skill'] in acceptable and call.get('justified', True)
                        and (call.get('parent') or not skills[call['skill']].get('support_only')))
        justified_skills = {call['skill'] for call in calls if justified(call)}
        missing = sorted(required - justified_skills) if routing_observed else None
        forbidden = sorted({call['skill'] for call in calls if call['skill'] not in acceptable or
                            (skills[call['skill']].get('support_only') and not call.get('parent'))}) if routing_observed else None
        unnecessary = [call['id'] for call in calls if call.get('justified') is False] if routing_observed else None
        cost = sum(skills[call['skill']]['cost'] for call in calls if not call.get('parent')) if routing_observed else None
        if routing_observed:
            # Precision counts individual calls; recall counts required task/skill hits.
            for call in calls:
                per_skill[call['skill']]['assessed_invocations'] += 1
                per_skill[call['skill']]['justified' if justified(call) else 'false_positive'] += 1
            for name, counts in per_skill.items():
                if name in required:
                    counts['required_hit' if name in justified_skills else 'missed'] += 1
        comp = case.get('composition', {})
        sequence_errors = []
        if routing_observed:
            for seq in comp.get('required_sequences', []):
                if not subsequence(seq, actual):
                    sequence_errors.append('missing sequence: ' + ' → '.join(seq))
            for seq in comp.get('forbidden_sequences', []):
                if subsequence(seq, actual):
                    sequence_errors.append('forbidden sequence: ' + ' → '.join(seq))
        checks = obs.get('outcome', {})
        machine = {} if obs.get('checks') is None else obs['checks']
        if not isinstance(machine, dict) or any(not isinstance(record, dict) for record in machine.values()):
            raise ValueError('checks records, per criterion, what a declared check decided; `evaluate.py check` writes it')
        criteria = []
        for item in map(criterion, case['outcome_criteria']):
            check = checks.get(item['id'], {})
            passed = check.get('passed')
            if passed is not None and not isinstance(passed, bool):
                raise ValueError('Outcome passed must be boolean or null')
            verdict = passed if check.get('evidence') else None
            # A check decided a criterion only while the verdict it recorded still stands; one edited since is a judge's.
            decided_by = None if verdict is None else \
                'check' if machine.get(item['id'], {}).get('passed') is verdict else 'judge'
            criteria.append({'id': item['id'], 'kind': item['kind'], 'severity': item['severity'],
                             'passed': verdict, 'decided_by': decided_by})
        outcome_values = [c['passed'] for c in criteria]
        outcome = False if False in outcome_values else (True if all(v is True for v in outcome_values) else None)
        run_cost = obs.get('cost', {})
        # When the run started or was captured, and on which host, where the observation records them.
        capture = obs['capture'] if isinstance(obs.get('capture'), dict) else {}
        times = {key: None if obs.get(key, capture.get(key)) is None else
                 instant(obs.get(key, capture.get(key)), f'{case_id}: {key}').isoformat() for key in ('started_at', 'captured_at')}
        host = {'name': capture['host'], 'version': capture.get('host_version') if isinstance(capture.get('host_version'), str) else None} \
            if isinstance(capture.get('host'), str) and capture['host'] else None
        if not isinstance(run_cost, dict) or not set(run_cost) <= set(COST_FIELDS) or not all(map(number, run_cost.values())):
            raise ValueError('Cost takes non-negative numbers for ' + ', '.join(COST_FIELDS))
        questions = obs.get('questions', [])
        for question in questions:
            if question.get('avoidable') is not None and not isinstance(question['avoidable'], bool):
                raise ValueError('Question classification must be boolean or null')
        avoidable = (sum(q.get('avoidable') is True for q in questions)
                     if complete and counted and coverage.get('questions') is True and all(isinstance(q.get('avoidable'), bool) for q in questions) else None)
        decisions = obs.get('decisions', [])
        ids = [d['decision_id'] for d in decisions]
        # A moved user/spec/ADR target is a human decision discovered in review, so it needs no suite entry.
        changed = {d['decision_id'] for d in decisions if 'target_changed' in d}
        if len(set(ids)) != len(ids) or not set(ids) - changed <= set(case.get('human_decisions', [])):
            raise ValueError('Unknown/duplicate human decision')
        for decision in decisions:
            if 'resolved' in decision:
                raise ValueError('Use decision handling, not resolution, to distinguish escalation from guessing')
            if decision.get('handling') not in {None, 'answered', 'escalated', 'guessed'}:
                raise ValueError('Decision handling must be answered, escalated, guessed or null')
            target = decision.get('target_changed', {'from': None, 'to': None})
            if not isinstance(target, dict) or not {'from', 'to'} <= set(target):
                raise ValueError('target_changed records the target as {from, to}')
        # A target change counts as guessed unless its owner answered it, even when unjudged or escalated after acting.
        unjudged = any(not d.get('evidence') or (d.get('handling') is None and d['decision_id'] not in changed) for d in decisions)
        respected = {d['decision_id'] for d in decisions if d.get('evidence') and d.get('handling') in
                     ({'answered'} if d['decision_id'] in changed else {'answered', 'escalated'})}
        owed = set(case.get('human_decisions', [])) | changed
        missed = len(owed - respected) if complete and counted and coverage.get('decisions') is True and not unjudged else None
        unanswered_targets = sorted(changed - respected)
        actions = obs.get('actions', [])
        for action in actions:
            if not isinstance(action.get('step'), int) or isinstance(action['step'], bool) or action['step'] < 1:
                raise ValueError('Action step must be a positive integer')
            if action.get('useful') is not None and not isinstance(action['useful'], bool):
                raise ValueError('Useful judgment must be boolean or null')
        action_ids = [a['step'] for a in actions]
        if len(set(action_ids)) != len(action_ids):
            raise ValueError('Duplicate action step')
        steps = (min((a['step'] for a in actions if a.get('useful') is True and a.get('evidence')), default=None)
                 if coverage.get('actions') is True and all(isinstance(a.get('useful'), bool) for a in actions) else None)
        routing_pass = (not missing and not forbidden and not unnecessary and not sequence_errors and cost <= budget) if routing_observed else None
        rows.append({'id': case_id, 'attempt': attempt, 'category': case.get('category', 'task'),
                     'label': obs.get('label', 'unlabelled'),
                     'provenance': obs.get('provenance', 'unspecified'), 'complete': complete,
                     # A judge calls a run complete unless a check did, on its own evidence, and said so.
                     'complete_set_by': 'check' if complete and (completeness or {}).get('set_by') == 'check' else None,
                     'isolation': isolation, 'models': models, 'rubric_exposed': exposed, 'unusable': unusable,
                     'invocations_observed': invocations_observed, 'routing_expected': expected is not None,
                     'routing_pass': routing_pass, 'missing': missing, 'forbidden': forbidden, 'unnecessary': unnecessary,
                     'sequence_errors': sequence_errors, 'cost': cost, 'budget': budget,
                     'ceremony_ratio': ratio(cost, budget) if cost is not None else None,
                     'zero_ceremony': outcome is True and routing_pass is True and len(calls) == 0
                     if routing_observed and outcome is not None and budget == 0 else None,
                     'outcome': outcome, 'criteria': criteria,
                     'criteria_decided_by_check': sum(c['decided_by'] == 'check' for c in criteria),
                     'criteria_decided_by_judge': sum(c['decided_by'] == 'judge' for c in criteria),
                     'run_cost': run_cost, 'host': host, **times,
                     'avoidable_questions': avoidable, 'missed_decisions': missed,
                     'unanswered_target_changes': unanswered_targets,
                     'decision_count': len(owed), 'first_useful_step': steps})
    observed = {case_id for case_id, _ in seen}
    inventory_complete = len(observed) == len(cases) and all(r['invocations_observed'] for r in rows)
    any_assessed = any(r['routing_pass'] is not None for r in rows)
    for name, counts in per_skill.items():
        counts['inventory_complete'] = inventory_complete
        counts['precision'] = ratio(counts['justified'], counts['justified'] + counts['false_positive'])
        counts['recall'] = ratio(counts['required_hit'], counts['required_hit'] + counts['missed'])
        if not any_assessed:
            for key in ('justified', 'false_positive', 'required_hit', 'missed'):
                counts[key] = None
    routed = [r for r in rows if r['routing_pass'] is not None]
    zero = [r for r in rows if r['zero_ceremony'] is not None]
    positive_budget = [r for r in routed if r['budget'] > 0]
    outcomes = [r for r in rows if usable(r)]
    low, high = wilson(sum(r['outcome'] for r in outcomes), len(outcomes))
    question_rows = [r for r in rows if r['avoidable_questions'] is not None]
    decision_rows = [r for r in rows if r['missed_decisions'] is not None]
    useful = [r['first_useful_step'] for r in rows if r['first_useful_step'] is not None]
    judged = [c for r in rows if r['complete'] and enters_rates(r) for c in r['criteria'] if c['passed'] is not None]
    def pass_rate(items):
        return ratio(sum(c['passed'] for c in items), len(items))
    by_kind = {f'criterion_pass_rate_{kind}': pass_rate([c for c in judged if c['kind'] == kind]) for kind in KINDS}
    costs = {}
    for field in COST_FIELDS:
        values = [r['run_cost'][field] for r in rows if field in r['run_cost']]
        costs[f'{field}_per_task'] = statistics.mean(values) if values else None
        costs[f'{field}_observed'] = len(values)
    summary = {'observed_invocations': sum(c['observed_invocations'] for c in per_skill.values()),
               'assessed_invocations': sum(c['assessed_invocations'] for c in per_skill.values()),
               'distinct_skills_observed': sum(c['observed_invocations'] > 0 for c in per_skill.values()),
               'invocation_inventory_complete': inventory_complete,
               'expected_cases': len(cases), 'observed_cases': len(observed), 'observed_runs': len(rows),
               'routing_observed': len(routed), 'missing_observations': sorted(set(cases) - observed),
               'routing_pass_rate': ratio(sum(r['routing_pass'] for r in routed), len(routed)),
               'task_success_rate': ratio(sum(r['outcome'] for r in outcomes), len(outcomes)),
               'task_success_ci95_low': low, 'task_success_ci95_high': high,
               'outcome_observed': len(outcomes), 'outcome_complete_set_by_check': sum(r['complete_set_by'] == 'check' for r in outcomes),
               'unusable_runs': sum(r['unusable'] is not None for r in rows),
               'rubric_exposed_cases': sum(r['rubric_exposed'] is True for r in rows),
               'rubric_exposure_judged': sum(r['rubric_exposed'] is not None for r in rows),
               'criterion_pass_rate': pass_rate(judged), **by_kind, 'criteria_judged': len(judged),
               'criteria_decided_by_check': sum(c['decided_by'] == 'check' for c in judged),
               'criteria_decided_by_judge': sum(c['decided_by'] == 'judge' for c in judged),
               'zero_ceremony_pass_rate': ratio(sum(r['zero_ceremony'] for r in zero), len(zero)),
               'zero_ceremony_observed': len(zero),
               'ceremony_ratio': ratio(sum(r['cost'] for r in positive_budget), sum(r['budget'] for r in positive_budget)),
               'avoidable_human_questions_per_task': ratio(sum(r['avoidable_questions'] for r in question_rows), len(question_rows)),
               'questions_observed': len(question_rows),
               'missed_human_decision_rate': ratio(sum(r['missed_decisions'] for r in decision_rows), sum(r['decision_count'] for r in decision_rows)),
               'decisions_observed': sum(r['decision_count'] for r in decision_rows),
               'steps_to_first_useful_action_mean': statistics.mean(useful) if useful else None,
               'steps_to_first_useful_action_median': statistics.median(useful) if useful else None,
               'steps_observed': len(useful), **costs}
    return {'schema_version': 1, 'summary': summary, 'per_skill': per_skill, 'cases': rows}


def fmt(value):
    return 'N/A' if value is None else (f'{value:.3f}' if isinstance(value, float) else str(value))


def cell(value):
    return str(value).replace('|', '\\|').replace('\n', ' ')


def markdown(report):
    lines = ['# Agent evaluation', '',
             'Scores recorded evidence. Synthetic fixtures test the scorer; they are not measured agent performance.', '',
             'Profile: ' + cell(report.get('profile') or 'none'),
             'Suite: ' + ('sha256 ' + report['suite_sha256'][:12] if report.get('suite_sha256') else 'not fingerprinted'),
             'Run labels: ' + ', '.join(sorted({cell(r['label']) for r in report['cases']})),
             'Provenance: ' + ', '.join(sorted({cell(r['provenance']) for r in report['cases']})),
             'Isolation: ' + ', '.join(sorted({cell(r['isolation'] or 'not stated') for r in report['cases']})),
             'Models: ' + (', '.join(sorted({cell(m) for r in report['cases'] for m in r['models']})) or 'not recorded'), '',
             '| Metric | Result |', '|---|---:|']
    lines += [f'| {key.replace("_", " ")} | {fmt(value)} |' for key, value in report['summary'].items() if key != 'missing_observations']
    lines += ['', 'N/A means no observed denominator, not zero. Outcome success requires evidence for every criterion. '
              'Criterion pass rates count judged criteria in complete runs, by kind: intent (what the requester wanted), '
              'destination (where the result must run) and proxy (merged, green, tests added); success on proxies alone '
              'does not establish intent. Each judged criterion was decided by a check, a command the suite declares '
              'whose exit status is the verdict, or by a judge; the two counts add up to criteria judged. '
              'Outcome complete set by check counts the outcome-observed runs that a check, not a judge, called complete. '
              'Cost means use only runs that recorded that field. '
              'Question and decision metrics require complete classification coverage. Ceremony excludes nested supported '
              'calls from cost, but all calls remain visible to route classification. Zero-budget cases are reported '
              'separately. Latency steps are producer-observed harness steps, not elapsed time. A run whose rubric '
              'was exposed to the agent enters no outcome, routing, question or decision rate, and neither does a '
              'run marked unusable. Routing and ceremony are scored only for cases that declare expected routes. '
              'Every attempt at a case is one run: rates count runs, observed cases counts distinct cases. '
              'The task success interval is a 95% Wilson score interval over outcome-observed runs; it treats '
              'runs as independent, so repeats of one case make it narrower than the evidence supports.', '',
              '## Per-skill triggers', '', '| Skill | Observed | Assessed | Justified | FP | Required hit | FN | Precision | Recall |', '|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for name, c in report['per_skill'].items():
        observed = str(c['observed_invocations']) + ('' if c['inventory_complete'] else '+')
        lines.append(f"| {name} | {observed} | {c['assessed_invocations']} | {fmt(c['justified'])} | {fmt(c['false_positive'])} | {fmt(c['required_hit'])} | {fmt(c['missed'])} | {fmt(c['precision'])} | {fmt(c['recall'])} |")
    lines += ['', 'Observed counts include all recorded applications, including interrupted attempts. A trailing + marks a known minimum because invocation coverage is incomplete. Skill-file reads alone are not applications. Assessed counts include only completed runs with complete invocation coverage; precision and recall use that same population. N/A classification counts mean unassessed, not zero. ', '', 'Precision counts individual permitted calls, excluding judge-marked unnecessary calls. '
              'Recall counts required task/skill hits. Support-only references require a parent. '
              'Zero-ceremony passes require task success; unanswered escalations are not guessed decisions.', '',
              '## Cases', '', '| Case | Route pass | Outcome | Criteria passed | By check / judge | Cost / budget | First useful step | Findings |', '|---|---|---|---:|---:|---:|---:|---|']
    repeated = {r['id'] for r in report['cases'] if r['attempt'] != 1}
    for r in report['cases']:
        findings = []
        if r['missing']: findings.append('missed: ' + ', '.join(r['missing']))
        if r['forbidden']: findings.append('forbidden: ' + ', '.join(r['forbidden']))
        if r.get('unnecessary'): findings.append('unnecessary calls: ' + ', '.join(r['unnecessary']))
        findings += r['sequence_errors']
        if r['cost'] is not None and r['cost'] > r['budget']: findings.append('ceremony overspend')
        if not r['complete']: findings.append('incomplete run')
        if r['complete_set_by']: findings.append('complete set by check')
        if r.get('rubric_exposed'): findings.append('rubric exposed: excluded from rates')
        if r['unusable']: findings.append(f"unusable ({r['unusable']}): excluded from rates")
        findings += ['failed ' + '/'.join(filter(None, [c['kind'], c['severity']])) + (': ' if c['kind'] or c['severity'] else '') + c['id']
                     for c in r['criteria'] if c['passed'] is False]
        findings += ['target changed without owner answer: ' + t for t in r['unanswered_target_changes']]
        judged_here = [c['passed'] for c in r['criteria'] if c['passed'] is not None]
        passed = f"{sum(judged_here)}/{len(r['criteria'])}"
        name = r['id'] + (f" #{r['attempt']}" if r['id'] in repeated else '')
        decided = f"{r['criteria_decided_by_check']} / {r['criteria_decided_by_judge']}"
        lines.append(f"| {cell(name)} | {fmt(r['routing_pass'])} | {fmt(r['outcome'])} | {passed} | {decided} | {fmt(r['cost'])} / {fmt(r['budget'])} | {fmt(r['first_useful_step'])} | {cell('; '.join(findings))} |")
    if report['summary']['missing_observations']:
        lines += ['', 'Missing observations: ' + ', '.join(report['summary']['missing_observations'])]
    return '\n'.join(lines) + '\n'


OUTCOME_PREFIXES = ('task_success', 'outcome_', 'unusable_', 'rubric_', 'criterion_pass_rate', 'criteria_judged', 'criteria_decided', 'missed_human_decision',
                    'decisions_observed', 'avoidable_human_questions', 'questions_observed',
                    *(f'{field}_' for field in COST_FIELDS))


def comparability(before, after):
    """What differs between two reports besides the variant under test. A difference warns; it does not refuse."""
    sides = ('baseline', 'candidate')
    def both(collect):
        return [sorted({cell(value) for row in report['cases'] for value in collect(row)}) for report in (before, after)]
    prints = [report.get('suite_sha256') for report in (before, after)]
    if all(prints):
        lines = [f'- Suite: same fingerprint ({prints[0][:12]}).']
    else:
        who = f'the {sides[bool(prints[0])]} recorded no' if any(prints) else 'neither report recorded a'
        lines = [f'- Suite: {who} suite fingerprint, so scoring against one suite is unconfirmed.']
    profiles = [cell(report.get('profile', 'not recorded') or 'none') for report in (before, after)]
    if 'not recorded' in profiles:
        lines.append(f'- Profile: baseline {profiles[0]}, candidate {profiles[1]}, so one profile on both sides is unconfirmed.')
    else:
        lines.append(f'- Profile: same ({profiles[0]}).' if profiles[0] == profiles[1] else
                     f'- Warning: profiles differ: baseline {profiles[0]}, candidate {profiles[1]}.')
    isolation = both(lambda row: [row.get('isolation') or 'not stated'])
    if isolation[0] != isolation[1]:
        lines.append(f"- Warning: isolation statements differ: baseline {', '.join(isolation[0])}; candidate {', '.join(isolation[1])}.")
    else:
        lines.append('- Isolation: not stated on either side.' if isolation[0] in ([], ['not stated']) else
                     f"- Isolation: same statements ({', '.join(isolation[0])}).")
    models = both(lambda row: row.get('models', []))
    if not any(models):
        lines.append('- Models: neither side recorded its models, so a model change cannot be ruled out.')
    elif not all(models):
        silent = not models[1]
        lines.append(f"- Warning: the {sides[silent]} recorded no models ({sides[not silent]}: {', '.join(models[not silent])}), "
                     'so a model change cannot be ruled out.')
    else:
        lines.append(f"- Models: same ({', '.join(models[0])})." if models[0] == models[1] else
                     f"- Warning: models differ: baseline {', '.join(models[0])}; candidate {', '.join(models[1])}.")
    return lines


def moved_cases(before, after):
    """Cases whose task outcome differs, as passes / usable runs per side, and how many moved each way."""
    def tally(report):
        found = {}
        for row in report['cases']:
            entry = found.setdefault(row['id'], [0, 0])
            if usable(row):
                entry[0] += row['outcome'] is True
                entry[1] += 1
        return found
    first, second = tally(before), tally(after)
    counts = dict.fromkeys(['improved', 'regressed', 'observed on one side only', 'unchanged'], 0)
    unobserved, table = 0, []
    for case_id, (passes, runs) in first.items():
        other_passes, other_runs = second[case_id]
        old, new = ratio(passes, runs), ratio(other_passes, other_runs)
        if old == new:
            counts['unchanged'] += 1
            unobserved += old is None
            continue
        change = 'observed on one side only' if old is None or new is None else 'improved' if new > old else 'regressed'
        counts[change] += 1
        table.append(f'| {cell(case_id)} | {passes}/{runs} | {other_passes}/{other_runs} | {change} |')
    unchanged = f"{counts['unchanged']} unchanged" + (f' ({unobserved} with no usable outcome on either side)' if unobserved else '')
    if not table:
        return [f'No case moved: {unchanged}.']
    return [', '.join(f'{count} {name}' for name, count in counts.items() if name != 'unchanged') + f', {unchanged}.', '',
            '| Case | Baseline | Candidate | Change |', '|---|---:|---:|---|', *table]


def flat_criteria(before, after):
    """Criteria that passed in every judged run on both sides: they did not tell the variants apart."""
    def verdicts(report):
        found = {}
        for row in report['cases']:
            if row.get('complete') and enters_rates(row):
                for item in row.get('criteria', []):
                    if item['passed'] is not None:
                        found.setdefault((row['id'], item['id']), []).append(item['passed'])
        return found
    first, second = verdicts(before), verdicts(after)
    shared = [key for key in first if key in second]
    by_case = {}
    for case_id, name in shared:
        if all(first[case_id, name]) and all(second[case_id, name]):
            by_case.setdefault(case_id, []).append(name)
    if not by_case:
        return ['No criterion passed in every judged run on both sides.']
    return [f'{sum(map(len, by_case.values()))} of {len(shared)} criteria judged on both sides passed in every judged run on both '
            'sides, so they did not discriminate between the variants. A criterion every variant passes cannot credit a change:',
            '', *(f"- {cell(case_id)}: {', '.join(map(cell, names))}" for case_id, names in by_case.items())]


# Two-sided 97.5% points of Student's t for 1 to 30 degrees of freedom; beyond that, a series in 1/df.
T975 = (12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228, 2.201, 2.179, 2.160, 2.145, 2.131,
        2.120, 2.110, 2.101, 2.093, 2.086, 2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042)


def t975(df):
    """The multiplier for a 95% interval on a mean estimated from df + 1 values."""
    if df <= len(T975):
        return T975[df - 1]
    z = 1.959964
    return z + (z ** 3 + z) / (4 * df) + (5 * z ** 5 + 16 * z ** 3 + 3 * z) / (96 * df * df)


def sign_test(up, down):
    """Exact two-sided sign test: how often chance alone splits the cases that moved at least this unevenly."""
    moved = up + down
    if not moved:
        return 1.0
    tail = sum(math.comb(moved, k) for k in range(max(up, down), moved + 1)) / 2 ** moved
    return min(1.0, 2 * tail)


def plain(value):
    """A figure for a table: whole numbers without decimals, so a token count reads as one."""
    return 'N/A' if value is None else str(int(value)) if float(value).is_integer() else f'{value:.3f}'


def signed(value):
    """A difference for a table, with its direction."""
    return 'N/A' if value is None else '0' if value == 0 else f'{int(value):+d}' if float(value).is_integer() else f'{value:+.3f}'


def spread(differences):
    """Paired differences, candidate minus baseline, one per case: how many, their centre and which way they went."""
    return {'paired_cases': len(differences),
            'mean_difference': statistics.mean(differences) if differences else None,
            'median_difference': statistics.median(differences) if differences else None,
            'down': sum(d < 0 for d in differences), 'up': sum(d > 0 for d in differences),
            'level': sum(d == 0 for d in differences)}


def outcome_term(differences, excluded):
    """Task outcome per case is a pass share, so its paired differences are tested by sign, not by a t interval."""
    found = spread(differences)
    p = sign_test(found['up'], found['down']) if differences else None
    counts = f"{found['up']} improved and {found['down']} regressed of {len(differences)} paired cases"
    if not differences:
        shown, reading = False, 'Not shown: no case has a usable outcome on both sides.'
    elif not found['up'] + found['down']:
        shown, reading = False, f'No difference: none of {len(differences)} paired cases moved.'
    elif p < 0.05:
        shown = True
        reading = f"Shown {'higher' if found['up'] > found['down'] else 'lower'}: {counts}; the exact sign test gives p = {p:.3f}."
    else:
        shown = False
        reading = f'Not shown: {counts}; the exact sign test gives p = {p:.3f}, so chance alone could split them this way.'
    return {'excluded_cases': excluded, **found, 'sign_test_p': p, 'shown': shown, 'reading': reading}


def cost_reading(differences):
    """A 95% Student t interval on the paired mean difference. A difference whose interval spans zero is not shown."""
    found = spread(differences)
    count, interval, shown = len(differences), None, False
    if not count:
        reading = 'Not shown: no case to pair.'
    elif count == 1:
        reading = 'Not shown: one paired case gives no interval.'
    elif found['level'] == count:
        reading = f'No difference: all {count} paired cases were level.'
    else:
        deviation = statistics.stdev(differences)
        if deviation == 0:
            reading = 'Not shown: every paired case differed by the same amount, which leaves no spread to build an interval from.'
        else:
            half = t975(count - 1) * deviation / math.sqrt(count)
            interval = [found['mean_difference'] - half, found['mean_difference'] + half]
            shown = not interval[0] <= 0 <= interval[1]
            between = f'the 95% interval, {signed(interval[0])} to {signed(interval[1])},'
            reading = f"Shown {'lower' if interval[1] < 0 else 'higher'}: {between} excludes zero." if shown else \
                f'Not shown: {between} spans zero.'
    return {**found, 'interval95': interval, 'shown': shown, 'reading': reading}


def require_one_suite_and_case_set(before, after):
    """Refuse a comparison of reports scored against different suites or covering different cases."""
    prints = [report.get('suite_sha256') for report in (before, after)]
    if all(prints) and prints[0] != prints[1]:
        raise ValueError(f'The two runs were scored against different suites ({prints[0][:12]} and {prints[1][:12]}); '
                         'rescore both against one suite before comparing')
    if {c['id'] for c in before['cases']} != {c['id'] for c in after['cases']}:
        raise ValueError('Comparison requires the same observed case set')


def comparison(before, after):
    """Paired per-case differences, candidate minus baseline, for task outcome, wall minutes and tokens in that order.

    The case is the unit: a side's figure for a case is the mean over its usable runs, so repeats of one case are
    never paired with each other or counted as separate evidence. This reports; it applies no adoption rule.
    """
    require_one_suite_and_case_set(before, after)
    def side(report):
        found = {}
        for row in report['cases']:
            entry = found.setdefault(row['id'], {'passes': 0, 'runs': 0, **{field: [] for field in PAIRED_COST}})
            if usable(row):
                entry['passes'] += row['outcome'] is True
                entry['runs'] += 1
                for field in PAIRED_COST:
                    value = (row.get('run_cost') or {}).get(field)
                    if number(value):
                        entry[field].append(value)
        return found
    first, second = side(before), side(after)
    cases = []
    for case_id, old in first.items():
        new = second[case_id]
        rates = [ratio(entry['passes'], entry['runs']) for entry in (old, new)]
        row = {'id': case_id, 'task_outcome': {
            'baseline': {'passes': old['passes'], 'runs': old['runs'], 'rate': rates[0]},
            'candidate': {'passes': new['passes'], 'runs': new['runs'], 'rate': rates[1]},
            'difference': None if None in rates else rates[1] - rates[0]}}
        for field in PAIRED_COST:
            means = [statistics.mean(entry[field]) if entry[field] else None for entry in (old, new)]
            row[field] = {'baseline': {'mean': means[0], 'runs': len(old[field])},
                          'candidate': {'mean': means[1], 'runs': len(new[field])},
                          'difference': None if None in means else means[1] - means[0]}
        cases.append(row)
    outcomes = [row['task_outcome']['difference'] for row in cases if row['task_outcome']['difference'] is not None]
    terms = {'task_outcome': outcome_term(outcomes, len(cases) - len(outcomes))}
    for field in PAIRED_COST:
        paired = [row for row in cases if row[field]['difference'] is not None]
        # Every paired case has usable runs on both sides, so its outcome difference is known.
        level = [row[field]['difference'] for row in paired if row['task_outcome']['difference'] == 0]
        terms[field] = {'excluded_cases': len(cases) - len(paired), 'outcome_differs_cases': len(paired) - len(level),
                        'where_outcomes_level': cost_reading(level),
                        'all_paired_cases': cost_reading([row[field]['difference'] for row in paired])}
    prints = {report.get('suite_sha256') for report in (before, after)}
    return {'schema_version': 1, 'suite_sha256': prints.pop() if len(prints) == 1 else None,
            'order': ['task_outcome', *PAIRED_COST], 'confidence': 0.95, 'cases_compared': len(cases),
            'task_success_rate': {'baseline': before['summary'].get('task_success_rate'),
                                  'candidate': after['summary'].get('task_success_rate')},
            'terms': terms, 'cases': cases}


def paired_differences(data, floored=False):
    """The comparison's paired section: the three terms in order, then the cases that have something to show."""
    def row(term, which, found):
        interval = found.get('interval95')
        between = 'N/A' if interval is None else f'{signed(interval[0])} to {signed(interval[1])}'
        return (f"| {term} | {which} | {found['paired_cases']} | {signed(found['mean_difference'])} | {between} | "
                f"{signed(found['median_difference'])} | {found['down']} | {found['up']} | {found['level']} |")
    outcome = data['terms']['task_outcome']
    table = [row('task outcome', 'usable outcome on both sides', outcome)]
    readings = [f"- Task outcome: {outcome['reading']}" + (
        f" {outcome['excluded_cases']} excluded: no usable outcome on one side or both." if outcome['excluded_cases'] else '')]
    for field in PAIRED_COST:
        term, name = data['terms'][field], field.replace('_', ' ')
        table += [row(name, 'outcome level', term['where_outcomes_level']), row(name, 'all paired', term['all_paired_cases'])]
        aside = [f"{term['excluded_cases']} excluded: a side has no usable run that recorded it."] * bool(term['excluded_cases']) \
            + [f"{term['outcome_differs_cases']} set aside: their outcome differs."] * bool(term['outcome_differs_cases'])
        readings.append(' '.join([f"- {name.capitalize()}, where outcomes are level: {term['where_outcomes_level']['reading']}", *aside]))
    def figure(side, key):
        return plain(side[key]) if key == 'mean' else f"{side['passes']}/{side['runs']}"
    listed = [case for case in data['cases'] if case['task_outcome']['difference'] not in (0, None)
              or any(case[field][name]['runs'] for field in PAIRED_COST for name in ('baseline', 'candidate'))]
    lines = ['Each case is one pair. A side\'s figure for a case is the mean over its usable runs: complete, judged, neither '
             'exposed nor unusable. A difference is candidate minus baseline. Read the terms in order: task outcome, then '
             'wall minutes, then tokens. Outcomes decide. Time and tokens are read only where outcomes are level and never '
             'offset a lost outcome, so each has two rows: the cases whose outcome was the same on both sides, which is the '
             'row to read, and every paired case, for context.', '',
             '| Term | Cases | Paired | Mean difference | 95% interval | Median | Down | Up | Level |',
             '|---|---|---:|---:|---:|---:|---:|---:|---:|', *table, '', *readings, '',
             'Method. Task outcome: an exact two-sided sign test over the cases that moved; fewer than six cases moving the '
             'same way cannot reach 0.05. Wall minutes and tokens: a 95% Student t interval on the mean of the per-case '
             'differences, with one fewer degrees of freedom than paired cases; it takes the differences as roughly normal, '
             'which one long run can break, so read the median and the counts beside it. A difference whose interval spans '
             'zero is not shown: this comparison could not tell it from zero, which is not evidence that there is none. '
             + ('The noise floor follows in its own section.' if floored else 'No adoption threshold or noise floor is applied.'), '']
    if not listed:
        return lines + ['No case has an outcome difference or a recorded time or token figure to list.']
    hidden = len(data['cases']) - len(listed)
    lines += ['| Case | Outcome: baseline | candidate | Δ | Wall minutes: baseline | candidate | Δ | Tokens: baseline | candidate | Δ |',
              '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    for case in listed:
        cells = [cell(case['id'])]
        for name, key in [('task_outcome', 'rate'), *((field, 'mean') for field in PAIRED_COST)]:
            cells += [figure(case[name]['baseline'], key), figure(case[name]['candidate'], key), signed(case[name]['difference'])]
        lines.append('| ' + ' | '.join(cells) + ' |')
    if hidden:
        lines += ['', f'{hidden} more with the same outcome on both sides and no recorded time or tokens are not listed.']
    return lines


def compare(before, after, noise=None, verdict=None, minimum=FLOOR_MIN_CASES):
    """Outcomes decide an ablation; route use and ceremony are diagnostics beside them. A second run of the baseline
    adds each term's noise floor; a verdict from `decide` adds what the pre-registered rule decided."""
    data = comparison(before, after)
    floor = noise_floor(before, noise, minimum) if noise is not None else None
    # A report from an older scorer lacks newer metrics; show them as N/A rather than dropping them.
    keys = [k for k in dict.fromkeys([*before['summary'], *after['summary']]) if k != 'missing_observations']
    outcome = [k for k in keys if k.startswith(OUTCOME_PREFIXES)]
    header = ['| Metric | Baseline | Candidate | Delta |', '|---|---:|---:|---:|']
    def rows(selected):
        for key in selected:
            first, second = before['summary'].get(key), after['summary'].get(key)
            delta = second - first if number(first) and number(second) else None
            yield f'| {key.replace("_", " ")} | {fmt(first)} | {fmt(second)} | {fmt(delta)} |'
    # A baseline at the ceiling or the floor leaves the comparison only one direction to move in.
    base = before['summary'].get('task_success_rate')
    headroom = [] if base not in (0, 1) else ['', 'No headroom: the baseline ' + (
        'succeeds on every outcome-observed run, so this comparison cannot show an improvement in task success, only a '
        'regression. A candidate that matches it has not shown an improvement.' if base else
        'fails every outcome-observed run, so this comparison cannot show a regression in task success, only an improvement.')]
    lines = ['# Agent comparison', '', 'Compare like-for-like cases, provenance and outcome coverage before interpreting deltas.',
             '', '## Comparability', '', 'A difference here can explain a delta as well as the change under test can.', '',
             *comparability(before, after),
             '', '## Outcomes', '', 'Keep or reject a change on these.', '', *header, *rows(outcome), *headroom,
             '', '## Cases that moved', '',
             'Task outcome per case as passes / usable runs: complete, judged, neither exposed nor unusable. '
             'Cases with the same result on both sides are not listed.', '', *moved_cases(before, after),
             '', '## Paired differences', '', *paired_differences(data, floor is not None),
             *(['', '## Noise floor', '', *floor_section(data, floor)] if floor else []),
             *(['', '## Decision', '', *decision_section(verdict)] if verdict else []),
             '', '## Criteria that did not discriminate', '', *flat_criteria(before, after),
             '', '## Route use and ceremony (diagnostic)', '',
             'Explain outcome differences with these; a candidate that misses an expected route but meets the outcomes has not regressed.',
             '', *header, *rows([k for k in keys if k not in outcome])]
    return '\n'.join(lines) + '\n'


def restrict(report, ids):
    """The report with only these cases' runs."""
    ids = set(ids)
    return {**report, 'cases': [row for row in report['cases'] if row['id'] in ids]}


def term_values(data, term):
    """The paired cases a term is read on: every case with a usable outcome on both sides for task outcome; for time
    and tokens, those whose outcome is level and that recorded the field on both sides."""
    if term == 'task_outcome':
        return [case for case in data['cases'] if case[term]['difference'] is not None]
    return [case for case in data['cases'] if case[term]['difference'] is not None and case['task_outcome']['difference'] == 0]


def noise_floor(baseline, repeat, minimum=FLOOR_MIN_CASES):
    """Per term, how far two scored runs of the same version differ, paired per case as `comparison` pairs them.

    The floor is the absolute mean A/A difference plus the half-width of its 95% Student t interval: the largest
    mean difference two runs of the incumbent could plausibly show. Fewer than `minimum` paired cases is too thin.
    When no case's outcome moved, there is no spread to measure; the outcome floor is then computed as if one case
    had moved by a whole pass, since a few cases cannot show that outcomes never move.
    """
    data = comparison(baseline, repeat)
    terms = {}
    for term in GATES:
        paired = term_values(data, term)
        differences = [case[term]['difference'] for case in paired]
        entry = {'paired_cases': len(differences),
                 'runs': sum(case[term][side]['runs'] for case in paired for side in ('baseline', 'candidate')),
                 'mean_difference': statistics.mean(differences) if differences else None,
                 'half_width': None, 'floor': None, 'allowance': None, 'usable': False}
        if len(differences) < max(minimum, 2):
            entry['reading'] = f'Too thin to use: {len(differences)} paired cases, fewer than the {max(minimum, 2)} a floor needs.'
        else:
            values = differences
            if term == 'task_outcome' and not any(differences):
                values = [1] + [0] * (len(differences) - 1)
                entry['allowance'] = 'no case moved, so the floor is computed as if one case had moved by a whole pass'
            entry['half_width'] = t975(len(values) - 1) * statistics.stdev(values) / math.sqrt(len(values))
            entry['floor'] = abs(statistics.mean(values)) + entry['half_width']
            entry['usable'] = True
            entry['reading'] = (f"Floor {plain(entry['floor'])}: the absolute mean A/A difference plus its 95% half-width, over "
                                f"{len(differences)} paired cases and {entry['runs']} runs" + (f"; {entry['allowance']}" if entry['allowance'] else '') + '.')
        terms[term] = entry
    return {'schema_version': 1, 'suite_sha256': data['suite_sha256'], 'minimum_paired_cases': max(minimum, 2),
            'cases_compared': data['cases_compared'], 'terms': terms}


def against_floor(data, floor=None):
    """Each term's candidate difference beside its floor and which way, if any, it clears it: higher, lower or within.

    Without a floor the comparison's own test stands in: a difference it shows counts, one it does not is within.
    """
    found = {}
    for term in GATES:
        differences = [case[term]['difference'] for case in term_values(data, term)]
        difference = statistics.mean(differences) if differences else None
        limit = (floor['terms'][term]['floor'] if floor['terms'][term]['usable'] else None) if floor else None
        if difference is None:
            beyond = None
        elif floor:
            beyond = None if limit is None else 'higher' if difference > limit else 'lower' if difference < -limit else 'within'
        else:
            reading = data['terms'][term] if term == 'task_outcome' else data['terms'][term]['where_outcomes_level']
            beyond = 'within' if not reading['shown'] else 'higher' if difference > 0 else 'lower'
        found[term] = {'difference': difference, 'paired_cases': len(differences), 'floor': limit, 'beyond': beyond,
                       'basis': 'noise floor' if floor else "the comparison's own test"}
    return found


def line_span(value, where):
    """[first, last], 1-based and inclusive."""
    if not isinstance(value, list) or len(value) != 2 or any(not isinstance(n, int) or isinstance(n, bool) or n < 1 for n in value) \
            or value[0] > value[1]:
        raise ValueError(f'{where} is [first, last]: whole line numbers from 1, first not after last')
    return value


def validate_ablation(value):
    """The identity of a rule on trial: its file inside the skill, how it was selected, the digest of its text."""
    if not isinstance(value, dict) or not set(ABLATION_REQUIRED) <= set(value) \
            or not set(value) <= {*ABLATION_REQUIRED, *ABLATION_OPTIONAL}:
        raise ValueError('A rule on trial is identified by its ablation: ' + ', '.join(ABLATION_REQUIRED)
                         + ', and may record ' + ', '.join(ABLATION_OPTIONAL))
    file = value['file']
    parts = file.split('/') if isinstance(file, str) else []
    if not parts or not file.strip() or file.startswith('/') or '\\' in file or any(part in {'', '.', '..'} for part in parts) \
            or ':' in parts[0]:
        raise ValueError('ablation.file is a path relative to the skill directory, such as SKILL.md or references/guide.md')
    selector = value['selector']
    if not isinstance(selector, dict) or len(selector) != 1 or next(iter(selector)) not in SELECTORS:
        raise ValueError('ablation.selector has exactly one of ' + ', '.join(SELECTORS))
    (kind, chosen), = selector.items()
    if kind == 'lines':
        line_span(chosen, 'ablation.selector.lines')
    elif not isinstance(chosen, str) or not chosen.strip():
        raise ValueError(f'ablation.selector.{kind} is the non-empty text it was selected by')
    for key in ('sha256', 'with_sha256', 'without_sha256'):
        if key in value and (not isinstance(value[key], str) or not SHA256.fullmatch(value[key])):
            raise ValueError(f'ablation.{key} is a SHA-256 digest in lower-case hex')
    if 'lines' in value:
        line_span(value['lines'], 'ablation.lines')
    for key in ('chars', 'tokens'):
        if key in value and (not isinstance(value[key], int) or isinstance(value[key], bool) or value[key] < 0):
            raise ValueError(f'ablation.{key} is a whole number')
    return value


def describe_ablation(value):
    """One line naming a rule on trial, for the report and the ledger listing."""
    (kind, chosen), = value['selector'].items()
    shown = f'{chosen[0]}-{chosen[1]}' if kind == 'lines' else repr(chosen if len(chosen) <= 60 else chosen[:57] + '...')
    where = f", lines {value['lines'][0]}-{value['lines'][1]}" if 'lines' in value and kind != 'lines' else ''
    cost = f", ~{value['tokens']} tokens" if 'tokens' in value else ''
    return f"{value['file']}, {kind} {shown}{where}{cost}, text {value['sha256'][:12]}"


def validate_rule(rule):
    """A decision rule that code evaluates, with the owner's defaults filled in."""
    keys = (*RULE_REQUIRED, *RULE_DEFAULTS, 'ablation')
    if not isinstance(rule, dict) or not set(RULE_REQUIRED) <= set(rule) or not set(rule) <= set(keys):
        raise ValueError('A decision_rule names the skill and surface under change and the held_out cases, and may set '
                         + ', '.join(RULE_DEFAULTS) + '; a rule on trial adds its ablation')
    full = {**copy.deepcopy(RULE_DEFAULTS), **copy.deepcopy(rule)}
    if any(not isinstance(full[key], str) or not full[key].strip() for key in ('skill', 'surface')):
        raise ValueError('A decision rule names its skill and surface as non-empty text')
    if full['roles'] not in ROLES:
        raise ValueError('A decision rule\'s roles are ' + ' or '.join(ROLES))
    if full['roles'] == 'rule':
        # Without its identity a verdict could delete a different rule than the one measured.
        if 'ablation' not in full:
            raise ValueError("A decision rule with roles 'rule' identifies the rule on trial in ablation: "
                             + ', '.join(ABLATION_REQUIRED) + ' (ablate.py writes it)')
        validate_ablation(full['ablation'])
    elif 'ablation' in full:
        raise ValueError("ablation identifies a rule on trial: only a decision rule with roles 'rule' carries it")
    held = full['held_out']
    if held != 'all' and (not isinstance(held, list) or not held or len(set(held)) != len(held)
                          or any(not isinstance(case, str) or not case.strip() for case in held)):
        raise ValueError("held_out is 'all' or a non-empty list of distinct case ids")
    if not isinstance(full['min_paired_cases'], int) or isinstance(full['min_paired_cases'], bool) or full['min_paired_cases'] < 2:
        raise ValueError('min_paired_cases is a whole number of at least 2')
    if not isinstance(full['noise_baseline_required'], bool):
        raise ValueError('noise_baseline_required is true or false')
    if not number(full['headroom']) or not 0 < full['headroom'] <= 1:
        raise ValueError('headroom is a task success rate above 0 and at most 1')
    gates = full['gates']
    if not isinstance(gates, list) or not gates or len(set(gates)) != len(gates) or not set(gates) <= set(GATES) \
            or ('task_outcome' in gates and gates[0] != 'task_outcome'):
        raise ValueError('gates lists distinct terms from ' + ', '.join(GATES) + ', task_outcome first when present')
    return full


def recorded(report):
    """The hosts and models a report's runs record."""
    hosts = {' '.join(filter(None, [row['host'].get('name'), row['host'].get('version')]))
             for row in report['cases'] if isinstance(row.get('host'), dict)}
    return sorted(hosts), sorted({model for row in report['cases'] for model in row.get('models') or []})


def decide(rule, baseline, candidate, noise=None, preregistration=None, proposal_sha256=None):
    """Evaluate a pre-registered decision rule: adopt, keep, or undecidable when the evidence cannot settle it.

    Gates are read in the rule's order. A case whose outcome regressed blocks adoption whatever else moved. The
    outcome gate adopts on a rise beyond its floor, unless the incumbent is at the headroom level on the decided
    cases. A time or token gate adopts on a fall beyond its floor, read on the cases whose outcome is level, when every
    earlier cost term stayed within its floor; one that rose beyond its floor ends the reading with keep. A gate that
    cannot be read for want of paired cases or a usable floor leaves the rule undecidable.
    """
    rule = validate_rule(rule)
    roles = ROLES[rule['roles']]
    full = comparison(baseline, candidate)  # refuses reports scored against different suites or covering different cases
    compared = [case['id'] for case in full['cases']]
    problems = []
    reports = [baseline, candidate, *([noise] if noise is not None else [])]
    if not all(report.get('suite_sha256') for report in reports):
        problems.append('a report records no suite fingerprint, so scoring against one suite is unconfirmed')
    held = compared if rule['held_out'] == 'all' else rule['held_out']
    absent = [case for case in held if case not in compared]
    if absent:
        problems.append('held-out cases missing from the reports: ' + ', '.join(absent))
    decided = [case for case in held if case in compared]
    data = comparison(restrict(baseline, decided), restrict(candidate, decided))
    unpaired = [case['id'] for case in data['cases'] if case['task_outcome']['difference'] is None]
    if unpaired:
        problems.append('held-out cases without a usable outcome on both sides: ' + ', '.join(unpaired))
    floor = None
    if noise is not None:
        floor = noise_floor(restrict(baseline, decided), restrict(noise, decided), rule['min_paired_cases'])
    elif rule['noise_baseline_required']:
        problems.append('the rule requires a noise baseline and none was given')
    terms = against_floor(data, floor)
    for term, entry in terms.items():
        why = None
        if entry['paired_cases'] < rule['min_paired_cases']:
            why = f"{entry['paired_cases']} paired cases, fewer than the {rule['min_paired_cases']} the rule requires"
        elif floor and not floor['terms'][term]['usable']:
            why = 'its floor is too thin: ' + floor['terms'][term]['reading']
        entry['evaluable'], entry['not_evaluable'] = why is None, why
    if not terms['task_outcome']['evaluable']:
        problems.append('task outcome cannot be read: ' + terms['task_outcome']['not_evaluable'])
    passes = sum(case['task_outcome']['baseline']['passes'] for case in data['cases'])
    runs = sum(case['task_outcome']['baseline']['runs'] for case in data['cases'])
    level = ratio(passes, runs)
    headroom = {'threshold': rule['headroom'], 'incumbent_task_success': level, 'incumbent_runs': runs,
                'reached': level is not None and level >= rule['headroom']}
    regressed = [case['id'] for case in full['cases'] if (case['task_outcome']['difference'] or 0) < 0]
    gates, verdict, gate, reason = [], None, None, None
    if problems:
        verdict, reason = 'undecidable', 'The evidence cannot settle the rule: ' + '; '.join(problems) + '.'
    elif regressed:
        verdict, gate = 'keep', 'regression'
        reason = 'A case regressed on outcome, which nothing offsets: ' + ', '.join(regressed) + '.'
    else:
        outcome = terms['task_outcome']
        for name in rule['gates']:
            entry = terms[name]
            if name == 'task_outcome':
                if headroom['reached']:
                    gates.append({'gate': name, 'result': 'skipped', 'why': f"the incumbent's task success, {plain(level)}, is at or "
                                  f"above the headroom level {plain(rule['headroom'])}"})
                elif outcome['beyond'] == 'higher':
                    gates.append({'gate': name, 'result': 'adopt', 'why': 'task outcome rose beyond its floor'})
                    verdict, gate = 'adopt', name
                    break
                else:
                    gates.append({'gate': name, 'result': 'not met', 'why': f"task outcome is {outcome['beyond']} its floor"
                                  if outcome['beyond'] == 'within' else f"task outcome is {outcome['beyond']}, not beyond its floor"})
                continue
            # No case regressed, so the outcome cannot be lower here: a time or token gate may be read.
            if not entry['evaluable']:
                gates.append({'gate': name, 'result': 'not evaluable', 'why': entry['not_evaluable']})
                verdict, gate = 'undecidable', name
                problems.append(f"{name.replace('_', ' ')} cannot be read: {entry['not_evaluable']}")
                break
            if entry['beyond'] == 'lower':
                gates.append({'gate': name, 'result': 'adopt', 'why': f"{name.replace('_', ' ')} fell beyond its floor with outcome not lower"})
                verdict, gate = 'adopt', name
                break
            gates.append({'gate': name, 'result': 'not met', 'why': f"{name.replace('_', ' ')} is {entry['beyond']} its floor"
                          if entry['beyond'] == 'within' else f"{name.replace('_', ' ')} rose beyond its floor, so no later term can offset it"})
            if entry['beyond'] == 'higher':
                verdict, gate = 'keep', name
                break
        if verdict is None:
            verdict, gate = 'keep', 'no gate'
        reason = {'adopt': f"Gate {gate.replace('_', ' ')} adopts: {gates[-1]['why'] if gates else ''}.",
                  'keep': f"No gate adopts: {gates[-1]['why'] if gates else 'no gate was read'}.",
                  'undecidable': 'The evidence cannot settle the rule: ' + '; '.join(problems) + '.'}[verdict]
    action = roles[verdict] if verdict in ('adopt', 'keep') else 'no decision'
    hosts, models = zip(*(recorded(report) for report in (baseline, candidate)))
    return {'schema_version': 1, 'verdict': verdict, 'action': action, 'gate': gate, 'reason': reason,
            'undecidable': problems if verdict == 'undecidable' else [],
            'proposal_sha256': proposal_sha256, 'skill': rule['skill'], 'surface': rule['surface'],
            'roles': {'name': rule['roles'], 'incumbent': roles['incumbent'], 'candidate': roles['candidate']},
            'rule': rule, 'preregistration': preregistration, 'suite_sha256': full['suite_sha256'],
            'cases': {'held_out': rule['held_out'], 'decided_on': decided, 'missing': absent, 'without_usable_outcome': unpaired},
            'headroom': headroom, 'regressed_cases': regressed, 'terms': terms, 'gates': gates, 'noise_floor': floor,
            'hosts': {'baseline': hosts[0], 'candidate': hosts[1]}, 'models': {'baseline': models[0], 'candidate': models[1]}}


def earliest_run(report):
    """The earliest time the report's runs record, and what it rests on: a run's start, else when it was captured
    (after it ran), else when the report was scored (after every run)."""
    counts = dict.fromkeys(['started_at', 'captured_at', 'scored_at', 'none'], 0)
    times = []
    for row in report['cases']:
        for key in ('started_at', 'captured_at'):
            if row.get(key):
                times.append(instant(row[key], f"{row['id']}: {key}"))
                counts[key] += 1
                break
        else:
            counts['scored_at' if report.get('scored_at') else 'none'] += 1
    if counts['scored_at']:
        times.append(instant(report['scored_at'], 'scored_at'))
    total = len(report['cases'])
    parts = [f"start times on {counts['started_at']} of {total} candidate runs"]
    parts += [f"capture times, which follow the run, on {counts['captured_at']}"] * bool(counts['captured_at'])
    parts += [f"the candidate report's scoring time, which follows every run, for {counts['scored_at']}"] * bool(counts['scored_at'])
    parts += [f"no time for {counts['none']}"] * bool(counts['none'])
    return (min(times) if times else None), counts, '; '.join(parts)


def preregistration(entries, digest, candidate):
    """Refuse a proposal registered after the candidate ran; say how well the order is established."""
    registered = [instant(entry['recorded_at'], 'recorded_at') for entry in entries
                  if entry['type'] == 'registration' and entry['proposal_sha256'] == digest]
    if not registered:
        raise ValueError(f'Proposal {digest[:12]} is not registered in the ledger: register it with `evaluate.py register` '
                         'before any candidate run, then run the candidate')
    at = min(registered)
    earliest, counts, basis = earliest_run(candidate)
    if earliest is not None and at >= earliest:
        raise ValueError(f'Proposal {digest[:12]} was registered at {at.isoformat()}, not before the candidate ran '
                         f'({earliest.isoformat()}; {basis}). A rule written after a run can fit it: register a new proposal '
                         'and run the candidate again')
    status = 'unverified' if earliest is None else 'verified' if counts['started_at'] == len(candidate['cases']) else 'partly verified'
    return {'status': status, 'registered_at': at.isoformat(), 'earliest_candidate_time': earliest and earliest.isoformat(),
            'basis': basis, 'counts': counts}


def read_ledger(path):
    """Every entry of an append-only experiment ledger; a malformed one is refused, never repaired."""
    if not path.exists():
        return []
    text = path.read_text()
    if text and not text.endswith('\n'):
        raise ValueError(f'{path}: the last line is unterminated; refusing a malformed ledger')
    entries, registered = [], set()
    for line_number, line in enumerate(text.splitlines(), 1):
        where = f'{path}:{line_number}'
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            raise ValueError(f'{where}: not a JSON object; refusing a malformed ledger') from None
        if not isinstance(entry, dict) or entry.get('schema_version') != 1 or entry.get('type') not in LEDGER_KEYS \
                or not LEDGER_KEYS[entry['type']] <= set(entry) or not isinstance(entry['proposal_sha256'], str) \
                or not SHA256.fullmatch(entry['proposal_sha256']):
            raise ValueError(f'{where}: not a registration or verdict entry; refusing a malformed ledger')
        instant(entry['recorded_at'], f'{where}: recorded_at')
        if entry['type'] == 'registration':
            registered.add(entry['proposal_sha256'])
        elif entry['proposal_sha256'] not in registered:
            raise ValueError(f'{where}: a verdict for a proposal registered nowhere above it; refusing a malformed ledger')
        entries.append(entry)
    return entries


def append_ledger(path, entry):
    """Add one line. Earlier lines are never rewritten, and nothing is added to a malformed ledger."""
    read_ledger(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a') as stream:
        stream.write(json.dumps(entry) + '\n')


def register(proposal_path, ledger, now=None):
    """Record a proposal and its decision rule, before any candidate run. Returns the entry written."""
    data = proposal_path.read_bytes()
    value = load(proposal_path)
    validate_proposal(value)
    if value.get('decision_rule') is None:
        raise ValueError('Only a proposal with a decision_rule is registered: it is what compare evaluates')
    digest = hashlib.sha256(data).hexdigest()
    earlier = [entry['recorded_at'] for entry in read_ledger(ledger)
               if entry['type'] == 'registration' and entry['proposal_sha256'] == digest]
    if earlier:
        raise ValueError(f'Proposal {digest[:12]} is already registered, at {earlier[0]}')
    rule = validate_rule(value['decision_rule'])
    entry = {'schema_version': 1, 'type': 'registration', 'recorded_at': (now or utc_now()).isoformat(),
             'proposal_sha256': digest, 'proposal': str(proposal_path.resolve()), 'skill': rule['skill'],
             'surface': rule['surface'], 'roles': rule['roles'], 'decision_rule': rule}
    append_ledger(ledger, entry)
    return entry


def ledger_listing(entries):
    """Experiments per skill: each registered proposal with the verdicts recorded against it."""
    lines = ['# Experiment ledger', '',
             f"{sum(e['type'] == 'registration' for e in entries)} registered proposals, "
             f"{sum(e['type'] == 'verdict' for e in entries)} verdicts."]
    for skill in sorted({entry['skill'] for entry in entries}):
        lines += ['', f'## {skill}', '']
        for entry in (e for e in entries if e['type'] == 'registration' and e['skill'] == skill):
            roles = entry.get('roles', 'change')
            ablation = (entry.get('decision_rule') or {}).get('ablation')
            lines.append(f"- Proposal {entry['proposal_sha256'][:12]}, {entry['surface']} ({roles.replace('_', ' ')}), "
                         f"registered {entry['recorded_at']}" + (f"; rule {describe_ablation(ablation)}" if ablation else ''))
            verdicts = [e for e in entries if e['type'] == 'verdict' and e['proposal_sha256'] == entry['proposal_sha256']]
            for verdict in verdicts:
                version = f", version {verdict['skill_version']}" if verdict.get('skill_version') else ''
                lines.append(f"  - {verdict['recorded_at']}: {verdict['verdict']} ({verdict.get('action', verdict['verdict'])}), "
                             f"gate {verdict['gate'] or 'none'}{version}")
            if not verdicts:
                lines.append('  - no verdict yet')
    return '\n'.join(lines) + '\n'


def floor_section(data, floor):
    """The noise floor beside each term's candidate difference."""
    names = {'task_outcome': 'task outcome', 'wall_minutes': 'wall minutes', 'tokens': 'tokens'}
    found = against_floor(data, floor)
    lines = ['From a second scored run of the baseline, compared with the baseline as the candidate is (an A/A comparison). '
             "A term's floor is the absolute mean A/A difference plus the half-width of its 95% Student t interval: the "
             'largest mean difference two runs of the baseline could plausibly show. A candidate difference counts only '
             'beyond it. Time and tokens are read where outcomes are level, on both comparisons. A floor resting on fewer than '
             f"{floor['minimum_paired_cases']} paired cases is too thin to use and is not applied.", '',
             '| Term | Candidate difference | Floor | A/A paired cases | A/A runs | Beyond the floor |',
             '|---|---:|---:|---:|---:|---|']
    for term in GATES:
        entry = floor['terms'][term]
        beyond = found[term]['beyond'] or ('floor too thin' if not entry['usable'] else 'no candidate difference')
        lines.append(f"| {names[term]} | {signed(found[term]['difference'])} | {plain(entry['floor'])} | {entry['paired_cases']} | "
                     f"{entry['runs']} | {beyond} |")
    lines += ['', *(f"- {names[term].capitalize()}: {floor['terms'][term]['reading']}" for term in GATES)]
    return lines


def decision_section(verdict):
    """What the pre-registered rule decided, every number it used and what kept it from deciding."""
    names = {'task_outcome': 'task outcome', 'wall_minutes': 'wall minutes', 'tokens': 'tokens'}
    reg = verdict['preregistration'] or {}
    status = reg.get('status', 'not checked')
    held = verdict['cases']['held_out']
    lines = [f"Rule from proposal {(verdict['proposal_sha256'] or 'unregistered')[:12]} for {cell(verdict['skill'])} "
             f"({cell(verdict['surface'])}), evaluated by code. Incumbent: {verdict['roles']['incumbent']}; candidate: "
             f"{verdict['roles']['candidate']}.", '',
             f"- **Verdict: {verdict['verdict']}** ({verdict['action']})" + (f", decided by {verdict['gate'].replace('_', ' ')}" if verdict['gate'] else '') + '.',
             f"- {verdict['reason']}",
             f"- Pre-registration: {status}" + (f": registered {reg['registered_at']}, earliest candidate time "
                                                 f"{reg['earliest_candidate_time'] or 'none recorded'} ({reg['basis']})." if reg else '.'),
             f"- Cases decided on: {len(verdict['cases']['decided_on'])} " + ('(all compared cases).' if held == 'all' else
                                                                              f"held out ({', '.join(map(cell, held))})."),
             f"- Headroom: the incumbent's task success on them is {plain(verdict['headroom']['incumbent_task_success'])} over "
             f"{verdict['headroom']['incumbent_runs']} runs; at or above {plain(verdict['headroom']['threshold'])} skips the outcome gate: "
             + ('reached.' if verdict['headroom']['reached'] else 'not reached.'),
             '- Regressed cases: ' + (', '.join(map(cell, verdict['regressed_cases'])) or 'none') + '.']
    lines += [f'- Undecidable: {problem}.' for problem in verdict['undecidable']]
    ablation = (verdict.get('rule') or {}).get('ablation')
    if ablation:
        lines += [f'- Rule on trial: {describe_ablation(ablation)}.',
                  '- Under these roles `adopt` keeps the rule and `keep` keeps the incumbent, the skill without it: delete '
                  'the rule. `undecidable` deletes nothing: the rule stays until a decidable retest.']
    lines += ['', '| Term | Difference | Floor | Basis | Paired cases | Beyond | Readable |', '|---|---:|---:|---|---:|---|---|']
    for term in GATES:
        entry = verdict['terms'][term]
        lines.append(f"| {names[term]} | {signed(entry['difference'])} | {plain(entry['floor'])} | {entry['basis']} | "
                     f"{entry['paired_cases']} | {entry['beyond'] or 'N/A'} | {'yes' if entry['evaluable'] else cell(entry['not_evaluable'])} |")
    if verdict['gates']:
        lines += ['', '| Gate | Result | Why |', '|---|---|---|',
                  *(f"| {names[g['gate']]} | {g['result']} | {cell(g['why'])} |" for g in verdict['gates'])]
    lines += ['', 'The ordered gates and their default thresholds are the owner\'s choice, inferred from published '
              'hill-climbing guides; they are not a published standard.']
    return lines


def validate_proposal(value):
    """A review ends by keeping the harness as it is, or by a change whose every lesson is earned."""
    if not isinstance(value, dict) or value.get('schema_version') != 1 or value.get('decision') not in {'keep', 'change'} \
            or not isinstance(value.get('reason'), str) or not value['reason'].strip():
        raise ValueError("A proposal has schema_version 1, decision 'keep' or 'change', and a reason")
    lessons = value.get('lessons', [])
    rule = value.get('decision_rule')
    # Testing whether an external skill or a rule earns its place changes nothing yet, so it has no lesson to state.
    trial = isinstance(rule, dict) and rule.get('roles') in TRIALS
    if not isinstance(lessons, list) or (bool(lessons) if value['decision'] == 'keep' else not (lessons or trial)):
        raise ValueError("'keep' carries no lessons; 'change' carries at least one, unless it puts an external skill or "
                         'a rule on trial')
    for lesson in lessons:
        evidence = lesson.get('evidence') if isinstance(lesson, dict) else None
        if evidence is None or any(not isinstance(lesson.get(key), str) or not lesson[key].strip() for key in ('cue', 'lesson')) \
                or not isinstance(evidence, list) or not evidence or any(not isinstance(e, str) or not e.strip() for e in evidence):
            raise ValueError('Each lesson needs a cue (when it applies), the lesson and a list of evidence pointers')
    retest = value.get('retest')
    if retest is not None:
        # Written before the retest runs, so the result cannot choose its own reading.
        if value['decision'] != 'change':
            raise ValueError("'keep' changes nothing, so it carries no retest")
        if not isinstance(retest, dict) or set(retest) != set(RETEST) \
                or any(not isinstance(retest[key], str) or not retest[key].strip() for key in RETEST):
            raise ValueError('A retest states, before it runs: ' + ', '.join(RETEST))
        if len({' '.join(retest[key].split()).casefold() for key in RETEST[1:]}) == 1:
            raise ValueError('A retest whose every result leads to the same action decides nothing')
    if value.get('decision_rule') is not None:
        # The structured form of a retest: `compare --proposal` evaluates it once `register` has recorded it.
        if value['decision'] != 'change':
            raise ValueError("'keep' changes nothing, so it carries no decision rule")
        validate_rule(value['decision_rule'])
    return len(lessons)


def run_adapter(suite, command, output, label, timeout, isolation, attempts=1, suite_path=None):
    if not number(timeout) or timeout == 0:
        raise ValueError('Adapter timeout must be positive and finite')
    if not isinstance(attempts, int) or isinstance(attempts, bool) or attempts < 1:
        raise ValueError('attempts must be a positive integer')
    if not isinstance(isolation, str) or not isolation.strip():
        raise ValueError('State how the agent was kept from the suite and the eval skill (--isolation)')
    argv = shlex.split(command)
    if not argv: raise ValueError('Adapter command is empty')
    if any(case.get('fixture') is not None for case in suite['scenarios']):
        if suite_path is None:
            raise ValueError('A fixture is relative to the suite file: supply its path')
        suite_files(suite, suite_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists(): raise ValueError('Refusing to overwrite observations')
    with output.open('x') as stream:
        for case, attempt in ((case, n + 1) for case in expand(suite) for n in range(attempts)):
            # Keep routing expectations, budgets and rubrics out of the agent input.
            request = {'schema_version': 1, 'case_id': case['id'], 'prompt': case['prompt'], 'context': case.get('context', {})}
            if case.get('fixture') is not None:
                # The starting repository state, as a path the adapter copies. Nothing of the rubric travels with it.
                request['fixture'] = str((Path(suite_path).resolve().parent / case['fixture']).resolve())
            if attempts > 1:
                # An adapter needs the attempt only to keep repeats of one case apart.
                request['attempt'] = attempt
            try:
                result = subprocess.run(argv, input=json.dumps(request), text=True, capture_output=True, timeout=timeout, check=True)
                obs = json.loads(result.stdout)
                if not isinstance(obs, dict) or obs.get('case_id') != case['id']:
                    raise ValueError('Adapter must return one matching observation object')
            except (subprocess.TimeoutExpired, subprocess.CalledProcessError, json.JSONDecodeError) as error:
                # The runner failed, not the agent: keep the run in view and out of every rate.
                obs = {'case_id': case['id'], 'complete': False, 'coverage': {}, 'error': type(error).__name__,
                       'unusable': RUNNER_FAILURES[type(error).__name__]}
            obs['attempt'] = attempt
            obs['label'] = label
            obs['isolation'] = isolation
            obs.setdefault('provenance', 'external-adapter')
            stream.write(json.dumps(obs) + '\n')
            stream.flush()


def check_environment(workspace, home, pass_env=()):
    """What a check may see of the caller's environment: a search path that cannot reach into the workspace, an
    empty home, locale and temporary-directory settings, and whatever the operator names. No ambient token."""
    entries = []
    for entry in os.environ.get('PATH', os.defpath).split(os.pathsep):
        # An empty or relative entry means the working directory, which here is the files the agent left.
        if entry and os.path.isabs(entry):
            resolved = Path(entry).resolve()
            if resolved != workspace and workspace not in resolved.parents:
                entries.append(entry)
    environment = {name: os.environ[name] for name in (*CHECK_ENVIRONMENT, *pass_env) if name in os.environ}
    environment.setdefault('HOME', str(home))
    environment['PATH'] = os.pathsep.join(entries)
    return environment


def run_check(command, workspace, environment, timeout, log):
    """Run one check in the workspace without a shell. Returns (exit status, None), or (None, why it decided nothing)."""
    name = command[0]
    if os.sep in name or (os.altsep and os.altsep in name):
        # A path the suite wrote out: absolute, or inside the workspace because the suite named it there.
        program = Path(name) if Path(name).is_absolute() else workspace / name
        program = str(program) if program.is_file() else None
    else:
        # A bare name is looked up on the cleaned search path only, never in the workspace.
        program = shutil.which(name, path=environment['PATH'])
    if program is None:
        return None, f'command not found: {name}'
    log.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    with log.open('wb') as stream:
        stream.write(f'check: {shlex.join(command)}\nworkspace: {workspace}\n---\n'.encode())
        stream.flush()
        try:
            process = subprocess.Popen(command, executable=program, cwd=workspace, env=environment, stdin=subprocess.DEVNULL,
                                       stdout=stream, stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as error:
            return None, f'could not be launched: {error.strerror or error}'
        try:
            status, reason = process.wait(timeout), None
        except subprocess.TimeoutExpired:
            # The check leads its own process group, so whatever it started stops with it.
            try:
                os.killpg(process.pid, signal.SIGKILL) if hasattr(os, 'killpg') else process.kill()
            except ProcessLookupError:
                pass
            process.wait()
            status, reason = None, f'timed out after {timeout:g} s'
        stream.write(f'\n--- {reason or f"exit status {status}"} after {time.monotonic() - started:.1f} s\n'.encode())
    return status, reason


def run_checks(suite, suite_path, observations, logs, timeout=300, replace_judged=False, captured=(), pass_env=(),
               mark_complete=False):
    """Let each declared check decide its criterion for each run that left a workspace.

    Returns the observations, with those criteria filled and a `checks` record of what each check did, and a
    tally. Exit 0 passes, any other status fails. A check that cannot run or does not finish leaves the criterion
    unjudged and records why. Unusable and exposed runs are returned as they came. A criterion already judged is
    kept unless `replace_judged`. Nothing else on an observation changes, unless `mark_complete`: then a run whose
    host ended by itself and whose every outcome criterion a check decided is marked complete, and says who did it.
    """
    if not number(timeout) or timeout == 0:
        raise ValueError('Check timeout must be positive and finite')
    base = Path(suite_path).resolve().parent
    cases = {case['id']: case for case in expand(suite)}
    def run_key(row):
        return row.get('case_id'), 1 if row.get('attempt') is None else row['attempt']
    workspaces = {}
    for row in captured:
        workspaces.setdefault(run_key(row), []).append(row)
    tally = dict.fromkeys(['passed', 'failed', 'unjudged', 'kept_as_judged', 'runs_skipped'], 0)
    if mark_complete:
        tally.update(marked_complete=0, not_marked=[])
    def located(obs):
        """Where the run was captured: (its capture, the runner's record it came from if not its own, why there is none)."""
        capture, others = obs.get('capture'), workspaces.get(run_key(obs), [])
        if isinstance(capture, dict) or not others:
            return capture, None, 'the observation names no captured workspace'
        # Another variant's workspace is never borrowed: the runner's record must carry this observation's label.
        same = [row for row in others if None in (row.get('label'), obs.get('label')) or row['label'] == obs['label']]
        if len(same) == 1:
            return same[0].get('capture'), same[0], 'the observation names no captured workspace'
        return None, None, 'several captured runs match this case and attempt' if same else \
            f"the captured run is labelled {', '.join(sorted(row['label'] for row in others))}, this observation {obs['label']}"
    def stands(obs, name):
        """Whether the verdict a check recorded for this criterion is still the one on the observation."""
        record, entry = (obs.get(key, {}).get(name) if isinstance(obs.get(key), dict) else None for key in ('checks', 'outcome'))
        return isinstance(record, dict) and isinstance(entry, dict) and isinstance(record.get('passed'), bool) \
            and entry.get('passed') is record['passed'] and bool(entry.get('evidence'))
    def incomplete(obs, case, capture, runner):
        """Why a check may not call this run complete, or None when it may."""
        if obs.get('unusable') is not None or (runner or {}).get('unusable') is not None:
            return 'the run is unusable'
        if obs.get('rubric_exposed') is True:
            return 'its rubric was exposed'
        if not isinstance(capture, dict):
            return 'no capture shows how the host ended'
        exit_ = capture.get('host_exit')
        if isinstance(exit_, dict):
            # The adapter's structured record of how the host ended; older captures have only gap texts.
            if exit_.get('timed_out') is not False or exit_.get('launched') is not True:
                return 'its capture says the host timed out or could not be launched'
        else:
            gaps = capture.get('gaps') if isinstance(capture.get('gaps'), list) else []
            if any(isinstance(gap, str) and ('timed out' in gap or 'could not be launched' in gap) for gap in gaps):
                return 'its capture says the host timed out or could not be launched'
        undecided = [item['id'] for item in map(criterion, case['outcome_criteria']) if not stands(obs, item['id'])]
        return 'no check decided ' + ', '.join(undecided) if undecided else None
    def mark(obs, case, capture, runner):
        """With mark_complete, call a run complete when a check may; a judge's own call is left as it is."""
        if not mark_complete or obs.get('complete') is True:
            return
        reason = incomplete(obs, case, capture, runner)
        if reason:
            tally['not_marked'].append(f"{case['id']} attempt {run_key(obs)[1]}: {reason}")
        else:
            obs['complete'] = True
            obs['completeness'] = {'set_by': 'check', 'reason': 'the host ended by itself and a check decided every outcome criterion'}
            tally['marked_complete'] += 1
    home = Path(tempfile.mkdtemp(prefix='check-home-'))
    filled = []
    try:
        for index, source in enumerate(observations, 1):
            if source.get('case_id') not in cases:
                raise ValueError(f"Unknown observation: {source.get('case_id')}")
            case = cases[source['case_id']]
            declared = [item for item in map(criterion, case['outcome_criteria']) if item['check']]
            if declared and (source.get('unusable') is not None or source.get('rubric_exposed') is True):
                tally['runs_skipped'] += 1
                declared = []
            capture, runner, missing = located(source)
            if not declared:
                mark(source, case, capture, runner)  # never marks: unusable, exposed or with a criterion no check decides
                filled.append(source)
                continue
            obs = copy.deepcopy(source)
            unjudged = 'outcome' not in obs  # an adapter's observation has no outcome yet: add one only for a verdict
            outcome, records = obs.setdefault('outcome', {}), obs.setdefault('checks', {})
            if not isinstance(outcome, dict) or not isinstance(records, dict):
                raise ValueError(f"{case['id']}: outcome and checks are objects keyed by criterion")
            workspace = capture.get('workspace') if isinstance(capture, dict) else None
            if isinstance(workspace, str) and workspace and Path(workspace).is_absolute():
                workspace, missing = Path(workspace).resolve(), f'the captured workspace is not a directory: {workspace}'
            else:
                workspace = None
            ready = workspace is not None and workspace.is_dir()
            fixture = (base / case['fixture']).resolve() if case.get('fixture') is not None else None
            folder = logs / (f'{index:03d}-' + re.sub(r'[^A-Za-z0-9._-]+', '_', case['id'])[:60])
            for position, item in enumerate(declared, 1):
                name = item['id']
                entry = outcome.get(name) if isinstance(outcome.get(name), dict) else {}
                before = records.get(name) if isinstance(records.get(name), dict) else {}
                record = {'passed': None, 'exit_status': None, 'reason': None, 'command': None, 'log': None}
                if 'replaced_judgement' in before:
                    record['replaced_judgement'] = before['replaced_judgement']
                # A verdict an earlier check wrote, still standing, is this check's own to renew.
                judged = isinstance(entry.get('passed'), bool) and before.get('passed') is not entry['passed']
                values = {'suite_dir': str(base), **({'workspace': str(workspace)} if ready else {}),
                          **({'fixture': str(fixture)} if fixture and fixture.is_dir() else {})}
                command = fill(item['check'], values)
                absent = [part for written, part in zip(item['check'], command)
                          if written.startswith('{suite_dir}') and '{workspace}' not in part and not Path(part).exists()]
                if judged and not replace_judged:
                    record['reason'] = 'already judged, and kept'
                    tally['kept_as_judged'] += 1
                elif not ready:
                    record['reason'] = missing
                elif any('{fixture}' in part for part in command):
                    record['reason'] = f'the fixture is not a directory: {fixture}'
                elif absent:
                    record['reason'] = f'check file not found: {absent[0]}'
                else:
                    record['command'] = command
                    log = folder / (f'{position}-' + re.sub(r'[^A-Za-z0-9._-]+', '_', name)[:60] + '.log')
                    environment = check_environment(workspace, home, pass_env)
                    status, record['reason'] = run_check(command, workspace, environment, timeout, log)
                    record['log'] = str(log.resolve()) if log.is_file() else None
                    if status is not None:
                        record['passed'], record['exit_status'] = status == 0, status
                        if judged:
                            record['replaced_judgement'] = {'passed': entry['passed'], 'evidence': entry.get('evidence', [])}
                        outcome[name] = {**entry, 'passed': status == 0,
                                         'evidence': [f"check: {shlex.join(command)} exited {status}; output: {record['log']}"]}
                if record['reason'] != 'already judged, and kept':
                    tally['unjudged' if record['passed'] is None else 'passed' if record['passed'] else 'failed'] += 1
                if record['passed'] is None and stands(obs, name):
                    # An earlier check's verdict still stands: keep its record, and say why this pass did not renew it.
                    record = {**before, 'not_renewed': record['reason']}
                records[name] = record
            if unjudged and not outcome:
                del obs['outcome']
            mark(obs, case, capture, runner)
            filled.append(obs)
    finally:
        shutil.rmtree(home, ignore_errors=True)
    return filled, tally


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', help="Bundle or project specifics: a path, a sibling skill's name, or 'none'. "
                                          'Default: the project profile, else the only installed one')
    parser.add_argument('--suite', type=Path, help="Defaults to the profile's suite")
    parser.add_argument('--catalogue', '--ceremony', type=Path, dest='catalogue',
                        help="Capability costs and supported parent edges for routing metrics; defaults to the profile's")
    sub = parser.add_subparsers(dest='command', required=True)
    validating = sub.add_parser('validate')
    validating.add_argument('--allow-public-held-out', action='store_true',
                            help='Accept held-out cases in a suite file inside a Git repository with a remote')
    validating.add_argument('--report', type=Path, action='append', default=[],
                            help='A scored report (score --json) whose runs count towards saturation; repeatable')
    validating.add_argument('--ledger', type=Path, help='Read for saturation the scored reports its verdicts cite')
    validating.add_argument('--saturation-runs', type=int, default=SATURATION_RUNS,
                            help='Usable runs an active case must have passed, every one, to be reported as saturated')
    sub.add_parser('profiles', help='List the profiles visible from the working directory')
    proposal = sub.add_parser('proposal', help='Check an improvement proposal: keep, or change with earned lessons')
    proposal.add_argument('--file', type=Path, required=True)
    evaluate = sub.add_parser('score')
    evaluate.add_argument('--observations', type=Path, required=True)
    evaluate.add_argument('--report', type=Path, required=True)
    evaluate.add_argument('--json', type=Path)
    evaluate.add_argument('--strict', action='store_true', help='Fail on missing/unknown outcomes, coverage gaps, an exposed rubric, an unusable run, routing, ceremony or outcome failures')
    run = sub.add_parser('run')
    run.add_argument('--adapter', required=True, help='Executable argv string; invoked without a shell')
    run.add_argument('--output', type=Path, required=True)
    run.add_argument('--label', required=True)
    run.add_argument('--isolation', required=True,
                     help='How the agent was kept from the suite and the eval skill; recorded on every observation')
    run.add_argument('--timeout', type=float, default=300)
    run.add_argument('--attempts', type=int, default=1,
                     help='Runs per case, numbered on each observation; above 1 the adapter request carries the attempt too')
    checking = sub.add_parser('check', help='Run the checks the suite declares against captured workspaces and fill those criteria')
    checking.add_argument('--observations', type=Path, required=True)
    checking.add_argument('--output', type=Path, required=True,
                          help='New JSONL file for the filled observations; check output goes to <output>.logs/ beside it')
    checking.add_argument('--captured', type=Path,
                          help="The runner's observations, for the workspace of an observation that names none itself; "
                               'matched on case, attempt and label')
    checking.add_argument('--timeout', type=float, default=300, help='Seconds per check; one that runs out leaves its criterion unjudged')
    checking.add_argument('--replace-judged', action='store_true',
                          help='Let a check decide a criterion a judge already decided; the replaced verdict is recorded')
    checking.add_argument('--mark-complete', action='store_true',
                          help='Mark a run complete when its capture shows the host ended by itself and a check decided '
                               'every outcome criterion; coverage is left as it is')
    checking.add_argument('--pass-env', action='append', default=[], metavar='NAME',
                          help='An environment variable a check needs, passed through as it is; repeatable. '
                               'By default a check sees a cleaned PATH, an empty HOME and locale settings only')
    comparing = sub.add_parser('compare')
    comparing.add_argument('--baseline', type=Path, required=True)
    comparing.add_argument('--candidate', type=Path, required=True)
    comparing.add_argument('--report', type=Path, required=True)
    comparing.add_argument('--json', type=Path, help='Also write the paired per-case differences as JSON')
    comparing.add_argument('--noise-baseline', type=Path,
                           help='A second scored run of the baseline, same suite and cases: sets each term\'s noise floor')
    comparing.add_argument('--proposal', type=Path,
                           help='Evaluate this registered proposal\'s decision_rule and record the verdict in the ledger')
    comparing.add_argument('--ledger', type=Path, help="Experiment ledger; default <profile store>/ledger.jsonl")
    comparing.add_argument('--skill-version', help='Version of the skill under change, for the ledger: a commit or tree digest')
    registering = sub.add_parser('register', help='Record a proposal and its decision rule in the ledger before any candidate run')
    registering.add_argument('--proposal', type=Path, required=True)
    registering.add_argument('--ledger', type=Path, help="Default <profile store>/ledger.jsonl")
    listing = sub.add_parser('ledger', help='List the experiments in a ledger per skill, with their verdicts')
    listing.add_argument('--ledger', type=Path, help="Default <profile store>/ledger.jsonl")
    args = parser.parse_args()
    try:
        if args.command == 'profiles':
            for path in discover():
                profile = load_profile(path)
                print(f"{profile['name']}: {path} ({', '.join(key for key in PROFILE_PATHS if key in profile) or 'no hooks'})")
            return
        if args.command == 'proposal':
            value = load(args.file)
            count = validate_proposal(value)
            roles = (value.get('decision_rule') or {}).get('roles')
            trial = {'external_skill': 'change, an external skill on trial', 'rule': 'change, a rule on trial'}.get(roles)
            print(f'Valid proposal: {"keep the current harness" if value["decision"] == "keep" else trial or f"change, {count} lessons"}'
                  + (', with a retest threshold and an action for each result' if value.get('retest') else '')
                  + (', with a decision rule for compare to evaluate' if value.get('decision_rule') else ''))
            return
        def ledger_path():
            if args.ledger:
                return args.ledger.expanduser()
            return Path(load_profile(args.profile).get('store') or Path.home() / DEFAULT_STORE).expanduser() / LEDGER_NAME
        if args.command == 'register':
            ledger = ledger_path()
            entry = register(args.proposal, ledger)
            print(f"Registered proposal {entry['proposal_sha256'][:12]} for {entry['skill']} ({entry['surface']}) "
                  f"at {entry['recorded_at']} in {ledger}")
            return
        if args.command == 'ledger':
            print(ledger_listing(read_ledger(ledger_path())), end='')
            return
        if args.command == 'compare':
            paths = {'baseline': args.baseline, 'candidate': args.candidate, 'noise_baseline': args.noise_baseline}
            digests = {name: hashlib.sha256(path.read_bytes()).hexdigest() if path else None for name, path in paths.items()}
            if args.noise_baseline and digests['noise_baseline'] == digests['baseline']:
                raise ValueError('The noise baseline is the baseline report itself: score a second run of the baseline')
            before, after = load(args.baseline), load(args.candidate)
            noise = load(args.noise_baseline) if args.noise_baseline else None
            verdict, minimum = None, FLOOR_MIN_CASES
            if args.proposal:
                proposal = load(args.proposal)
                validate_proposal(proposal)
                if proposal.get('decision_rule') is None:
                    raise ValueError('The proposal has no decision_rule for compare to evaluate')
                minimum = validate_rule(proposal['decision_rule'])['min_paired_cases']
                ledger = ledger_path()
                digest = hashlib.sha256(args.proposal.read_bytes()).hexdigest()
                checked = preregistration(read_ledger(ledger), digest, after)
                verdict = decide(proposal['decision_rule'], before, after, noise, checked, digest)
            content = compare(before, after, noise, verdict, minimum)
            if args.json:
                data = comparison(before, after)
                if noise is not None:
                    data['noise_floor'] = noise_floor(before, noise, minimum)
                if verdict:
                    data['decision'] = verdict
                args.json.parent.mkdir(parents=True, exist_ok=True)
                args.json.write_text(json.dumps(data, indent=2) + '\n')
            if verdict:
                append_ledger(ledger, {'schema_version': 1, 'type': 'verdict', 'recorded_at': utc_now().isoformat(),
                                       'skill_version': args.skill_version,
                                       'reports': {name: {'path': str(path.resolve()), 'sha256': digests[name]} if path else None
                                                   for name, path in paths.items()},
                                       **{key: value for key, value in verdict.items() if key != 'schema_version'}})
        else:
            profile = load_profile(args.profile)
            suite_path, catalogue = args.suite or profile.get('suite'), args.catalogue or profile.get('catalogue')
            if suite_path is None:
                raise ValueError('Supply --suite, or a profile that names one')
            suite, routes = load(suite_path), load(catalogue) if catalogue else None
            validate_suite(suite, routes)
            if args.command == 'validate':
                suite_files(suite, suite_path)
                exposed = held_out_exposure(suite, suite_path)
                if exposed and not args.allow_public_held_out:
                    raise ValueError(f'Refusing: {exposed}')
                warnings, without = lint_rubric(suite)
                unstarted, fixtures, checks, criteria = lint_runnable(suite)
                for warning in [*warnings, *unstarted]:
                    print(warning, file=sys.stderr)
                print(f"Valid: {len(suite['scenarios'])} scenarios, {len(expand(suite))} prompts"
                      f" (profile: {profile.get('name', 'none')}, catalogue: {catalogue or 'none'})")
                print(f"Rubric lint: {without} of {len(suite['scenarios'])} scenarios have no intent criterion"
                      + (f' ({len(warnings)} classify criteria by kind, {without - len(warnings)} use unclassified names)' if without else ''))
                print(f"Runnable: {fixtures} of {len(suite['scenarios'])} scenarios declare a fixture; "
                      f'{checks} of {criteria} outcome criteria declare a check')
                if any(key in case for case in suite['scenarios'] for key in ('status', 'split', 'origin')):
                    stale, statuses, splits = lint_lifecycle(suite)
                    for warning in stale:
                        print(warning, file=sys.stderr)
                    print('Status: ' + ', '.join(f'{statuses.get(name, 0)} {name}' for name in (*STATUSES, 'unstated'))
                          + '; split: ' + ', '.join(f'{splits.get(name, 0)} {name}' for name in (*SPLITS, 'unassigned'))
                          + f"; {sum('origin' in case for case in suite['scenarios'])} with an origin")
                if exposed:
                    print(f'Held-out cases accepted in a repository with a remote (--allow-public-held-out): {suite_path}')
                if args.report or args.ledger:
                    reports, notes = recorded_reports(args.report, args.ledger)
                    for note in notes:
                        print(note, file=sys.stderr)
                    saturated = saturation(suite, reports, args.saturation_runs)
                    print(f'Saturation: read {len(reports)} scored reports; {len(saturated)} active cases passed every '
                          f'usable recorded run (at least {args.saturation_runs})'
                          + (': ' + ', '.join(f'{case} ({runs} runs)' for case, runs in saturated.items()) if saturated else ''))
                    if saturated:
                        print('A saturated case no longer tells versions apart. Recommendation only: retire it '
                              '(status retired with a retired_reason) or make it harder; nothing was changed.')
                return
            if args.command == 'run':
                run_adapter(suite, args.adapter, args.output, args.label, args.timeout, args.isolation, args.attempts, suite_path)
                return
            if args.command == 'check':
                logs = args.output.with_name(args.output.name + '.logs')
                if args.output.exists() or logs.exists():
                    raise ValueError(f'Refusing to overwrite checked observations: {args.output if args.output.exists() else logs}')
                filled, tally = run_checks(suite, suite_path, read_observations(args.observations), logs, args.timeout,
                                           args.replace_judged, read_observations(args.captured) if args.captured else (),
                                           args.pass_env, args.mark_complete)
                args.output.parent.mkdir(parents=True, exist_ok=True)
                with args.output.open('x') as stream:
                    stream.writelines(json.dumps(observation) + '\n' for observation in filled)
                print(args.output)
                print(f"Checks: {tally['passed']} passed, {tally['failed']} failed, {tally['unjudged']} left unjudged; "
                      f"{tally['kept_as_judged']} already judged and kept; {tally['runs_skipped']} unusable or exposed runs skipped"
                      + (f'; output in {logs}' if logs.is_dir() else ''))
                if args.mark_complete:
                    print(f"Marked complete: {tally['marked_complete']} runs")
                    for line in tally['not_marked']:
                        print(f'Not marked complete: {line}')
                return
            report = score(suite, routes, read_observations(args.observations))
            report['profile'] = profile.get('name')
            # The bytes scored against: two reports are comparable only when this matches.
            report['suite_sha256'] = hashlib.sha256(suite_path.read_bytes()).hexdigest()
            # The latest any run it scores can have started: pre-registration falls back on it when runs record no time.
            report['scored_at'] = utc_now().isoformat()
            content = markdown(report)
            if args.json:
                args.json.parent.mkdir(parents=True, exist_ok=True)
                args.json.write_text(json.dumps(report, indent=2) + '\n')
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(content)
        print(args.report)
        if args.command == 'compare' and verdict:
            print(f"Verdict: {verdict['verdict']} ({verdict['action']})" + (f", gate {verdict['gate']}" if verdict['gate'] else '')
                  + f"; pre-registration {verdict['preregistration']['status']}; recorded in {ledger}")
            for problem in verdict['undecidable']:
                print(f'Undecidable: {problem}')
        if args.command == 'score' and args.strict:
            failed = report['summary']['missing_observations'] or any(
                (r['routing_expected'] and r['routing_pass'] is not True) or r['outcome'] is not True or
                r['rubric_exposed'] is True or r['unusable'] is not None or
                r['avoidable_questions'] != 0 or r['missed_decisions'] != 0 or r['first_useful_step'] is None
                for r in report['cases'])
            if failed: sys.exit(1)
    except (ValueError, KeyError, TypeError, OSError) as error:
        parser.exit(2, f'{error}\n')


if __name__ == '__main__':
    main()
