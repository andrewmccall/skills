#!/usr/bin/env python3
"""Measure whether a skill's description makes a host load it, and screen skills for what they cost.

probe   Runs each query of a file you write K times through adapter.py, each run in a clean home where
        only the skill under test (and any sibling skills you name) is installed, and decides from the
        captured session whether the skill was used. Reports each query's trigger rate, recall on the
        should-trigger queries and the false-trigger rate on the should-not-trigger queries, per split,
        with the tokens and time the probe spent. It measures; it changes nothing in the skill.
screen  For the skill directories you name, reports each skill's always-on listing cost per host, its
        body and bundled files, and the host limits its description passes or exceeds; with saved
        sessions you pass, how often each skill was applied. It ranks; it recommends nothing.

See references/triggering.md. No model is called here except by the host CLI the probe launches.
"""
import argparse
import concurrent.futures
import datetime
import hashlib
import json
import math
import os
import re
import sys
import time
from pathlib import Path

import adapter
from session import FORMATS, extract

SPLITS = ('train', 'held-out')
QUERY_KEYS = {'id', 'query', 'should_trigger', 'split', 'note'}
# A query file names the prompts a skill should answer: never install one where the agent can read it.
QUERY_MARKS = (b'"should_trigger"', b'should_trigger:')
CHARS_PER_TOKEN = 4  # an approximation for English text, not any host's tokenizer

# How the probe ends a run early, per host. None: the host has no limit that stops a prompt-mode run.
STOP = {
    'claude-code': {'flag': '--max-turns', 'default': 1,
                    'evidence': 'Claude Code CLI reference (documented; absent from `claude --help` 2.1.346)'},
    'codex': None,
    'github-copilot': None,
}
NO_STOP = {
    'codex': 'codex exec 0.177.1 has no turn or spend limit (`codex exec --help`): every run lasts the agent\'s whole '
             'turn. Give a read-only sandbox after `--`, and --timeout; a timed-out run is undecided.',
    'github-copilot': 'Copilot CLI 1.0.125 has no turn limit for `-p`: `--max-ai-credits` is a spend cap of at least '
                      '30 AI credits and `--max-autopilot-continues` applies to autopilot only (`copilot help limits`, '
                      '`copilot --help`). Every run lasts the agent\'s whole turn; use --timeout.',
}
DETECTION = {
    'claude-code': {
        'rule': 'A `Skill` tool call whose `skill` input names the skill (a `plugin:` prefix is ignored), or a '
                '`/<name>` command in a user message.',
        'level': 'Observed with a hosted model: Claude Code 2.1.347, December 2026.'},
    'github-copilot': {
        'rule': 'A `skill.invoked` record naming the skill, or a `skill` tool request naming it.',
        'level': 'Schema-derived: `skill.invoked` is in the session-events schema Copilot CLI ships. Observed only with '
                 'a stand-in model (Copilot CLI 1.0.125, December 2026): a `skill` tool request, then `skill.invoked` '
                 'in the saved event log. No hosted-model run.'},
    'codex': {
        'rule': 'A shell command in the `codex exec --json` stream whose text names `<name>/SKILL.md`: the agent '
                'opened the skill. Codex has no skill event; its own implicit-use detection reads the same signal.',
        'level': 'Inferred: Codex records no skill use. The command shape was observed only with a stand-in model '
                 '(codex-cli 0.177.1, December 2026).'},
}
SKILL_FILE = re.compile(r'(?:^|[^A-Za-z0-9_.-])([A-Za-z0-9][A-Za-z0-9_.-]*)/SKILL\.md\b')
SLASH_COMMAND = re.compile(r'<command-name>/([^<\s]+)</command-name>')
LISTED_LINE = re.compile(r'^- (\S+?):(?:\s|$)', re.M)
COPILOT_LISTED = re.compile(r'<name>([^<]+)</name>')

# Which mark keeps a skill out of a host's listing (explicit invocation only), and how that is known.
EXPLICIT_ONLY = {
    'claude-code': '`disable-model-invocation: true` in SKILL.md removes the skill from the model\'s context (documented: '
                   'code.claude.com skills page).',
    'codex': '`policy.allow_implicit_invocation: false` in agents/openai.yaml. Observed with a stand-in model, codex-cli '
             '0.177.1, December 2026: a skill with that policy was not listed, and one with only the SKILL.md mark was '
             'listed with its description.',
    'github-copilot': '`disable-model-invocation: true` in SKILL.md (documented field). Observed with a stand-in model, Copilot '
                      'CLI 1.0.125, December 2026: such a skill was left out of the system message.',
}

# Documented listing limits, with the evidence behind each. All read in December 2026.
LIMITS = {
    'claude-code': {
        'entry_chars': 1536,
        'text': 'Each entry\'s description plus when_to_use is cut at 1,536 characters; the whole listing gets about 1% '
                'of the context window (8,000 characters when unknown), and over budget the least-used skills lose '
                'their descriptions first.',
        'evidence': 'Documented: code.claude.com skills and settings pages, read 12 December 2026.'},
    'codex': {
        'name_chars': 64,
        'text': 'The catalogue gets 2% of the context window, capped at 10,000 tokens. By default (codex-cli 0.177.1) '
                'it lists each skill\'s name and file path only, without the description; `--disable '
                'omit_skill_descriptions` adds descriptions.',
        'evidence': 'Vendor source (openai/codex 640a5d9, skills_config.rs) for the budget; the default listing was '
                    'observed with a stand-in model.'},
    'github-copilot': {
        'description_chars': 1024, 'name_chars': 64,
        'text': 'A description may be at most 1,024 characters and a name at most 64. No listing budget is documented.',
        'evidence': 'Documented: github/docs 9fb6558, copilot-cli-reference/cli-command-reference.md.'},
}


def approximate_tokens(chars):
    return math.ceil(chars / CHARS_PER_TOKEN)


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# --- SKILL.md front matter ----------------------------------------------------------------------------------------

def scalar(value, more):
    """One YAML scalar from its first line and its indented continuation lines: plain, quoted, folded or literal."""
    if re.fullmatch(r'[>|][+-]?[0-9]?[+-]?', value):
        kept = [line for line in more]
        indent = min((len(line) - len(line.lstrip()) for line in kept if line.strip()), default=0)
        lines = [line[indent:] for line in kept]
        while lines and not lines[-1].strip():
            lines.pop()
        if value.startswith('|'):
            return '\n'.join(lines)
        folded, paragraph = [], []
        for line in lines:
            if line.strip():
                paragraph.append(line.strip())
            else:
                folded.append(' '.join(paragraph))
                paragraph = []
        folded.append(' '.join(paragraph))
        return '\n'.join(folded)
    text = ' '.join([value, *(line.strip() for line in more if line.strip())]).strip()
    if text.startswith('"'):
        try:
            return json.loads(text[:text.rindex('"') + 1])
        except ValueError:
            return text.strip('"')
    if text.startswith("'"):
        return text[1:text.rindex("'")].replace("''", "'") if text.count("'") > 1 else text.strip("'")
    return re.split(r'\s#', text, maxsplit=1)[0].strip()


def frontmatter(text):
    """The top-level fields of a SKILL.md's YAML front matter, as text, and the body after it.

    A small subset of YAML, enough for name, description and when_to_use: plain, quoted, folded (>) and literal
    (|) scalars. A nested value is kept as its joined text. Returns (fields, body, problems)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != '---':
        return {}, text, ['SKILL.md has no front matter']
    end = next((index for index in range(1, len(lines)) if lines[index].strip() in {'---', '...'}), None)
    if end is None:
        return {}, text, ['SKILL.md front matter is not closed']
    fields, block, index = {}, lines[1:end], 0
    while index < len(block):
        found = re.match(r'^([A-Za-z0-9_-]+):(?:[ \t]+(.*))?$', block[index])
        index += 1
        if not found:
            continue
        more = []
        while index < len(block) and (not block[index].strip() or block[index][:1] in {' ', '\t'}):
            more.append(block[index])
            index += 1
        fields[found.group(1)] = scalar((found.group(2) or '').strip(), more)
    return fields, '\n'.join(lines[end + 1:]), []


def skill_identity(path):
    """The skill directory's name and description, refusing a skill whose front matter names another skill."""
    path = Path(path).expanduser().resolve()
    fields, _, problems = frontmatter((path / 'SKILL.md').read_text(errors='replace'))
    if problems:
        raise ValueError(f'{path}: {problems[0]}')
    name = fields.get('name')
    if name != path.name:
        raise ValueError(f'{path}: the front matter names {name!r}; the host installs it as {path.name!r}. The Agent '
                         'Skills format requires the two to match, and the probe detects use by that one name')
    return {'name': name, 'description': fields.get('description') or '', 'source': str(path),
            'sha256': adapter.tree_digest(path)}


# --- query files --------------------------------------------------------------------------------------------------

def load_queries(path):
    """Validated queries from a JSON list, a JSON object with `queries`, or JSON Lines. Raises ValueError."""
    path = Path(path).expanduser()
    text = path.read_text()
    if path.suffix == '.jsonl':
        rows = []
        for line, item in enumerate(text.splitlines(), 1):
            if item.strip():
                try:
                    rows.append(json.loads(item))
                except ValueError as error:
                    raise ValueError(f'{path}:{line}: not JSON: {error}') from error
    else:
        try:
            data = json.loads(text)
        except ValueError as error:
            raise ValueError(f'{path}: not JSON: {error}') from error
        if isinstance(data, dict) and set(data) == {'queries'}:
            data = data['queries']
        if not isinstance(data, list):
            raise ValueError(f'{path}: give a list of queries, or an object whose only key is "queries"')
        rows = data
    queries, ids, texts = [], set(), set()
    for number, row in enumerate(rows, 1):
        where = f'{path}: query {number}'
        if not isinstance(row, dict):
            raise ValueError(f'{where} is not an object')
        unknown = sorted(set(row) - QUERY_KEYS)
        if unknown:
            raise ValueError(f'{where} has unknown keys {unknown}; allowed: {sorted(QUERY_KEYS)}')
        if not isinstance(row.get('query'), str) or not row['query'].strip():
            raise ValueError(f'{where} needs a non-empty "query" string')
        if type(row.get('should_trigger')) is not bool:
            raise ValueError(f'{where} needs "should_trigger": true or false')
        if 'split' in row and row['split'] not in SPLITS:
            raise ValueError(f'{where}: "split" is one of {list(SPLITS)}')
        identity = row.get('id', f'q{number}')
        if not isinstance(identity, str) or not identity.strip():
            raise ValueError(f'{where}: "id" is a non-empty string')
        if identity in ids:
            raise ValueError(f'{where}: the id {identity!r} is used twice')
        folded = ' '.join(row['query'].split()).casefold()
        if folded in texts:
            raise ValueError(f'{where} repeats an earlier query: a repeat counts twice; raise --runs instead')
        if 'note' in row and not isinstance(row['note'], str):
            raise ValueError(f'{where}: "note" is a string')
        ids.add(identity)
        texts.add(folded)
        queries.append({'id': identity, 'query': row['query'], 'should_trigger': row['should_trigger'],
                        **({'split': row['split']} if 'split' in row else {}), **({'note': row['note']} if 'note' in row else {})})
    classes = {query['should_trigger'] for query in queries}
    if classes != {True, False}:
        raise ValueError(f'{path}: give both should-trigger and should-not-trigger queries; near misses are what '
                         'show a description is too broad')
    return queries


def query_files(tree):
    """Files in a tree that read as a query file: an agent given the tree could read which prompts are tests."""
    found = []
    for current, folders, files in os.walk(tree):
        folders[:] = [folder for folder in folders if folder not in {'.git', 'node_modules'}]
        for name in files:
            path = Path(current) / name
            if path.suffix in {'.json', '.jsonl', '.yaml', '.yml'} and path.is_file() and path.stat().st_size < 5_000_000 \
                    and any(mark in path.read_bytes() for mark in QUERY_MARKS):
                found.append(path)
    return sorted(found)


def check_exposure(queries_path, trees):
    """The adapter's rubric refusal, applied to the query file: it is never inside anything given to the agent."""
    queries_path = Path(queries_path).expanduser().resolve()
    for tree in trees:
        tree = Path(tree).expanduser().resolve()
        if queries_path.is_relative_to(tree):
            raise ValueError(f'The query file {queries_path} is inside {tree}, which the agent is given: keep it outside')
        exposed = query_files(tree)
        if exposed:
            raise ValueError(f'{tree} holds a query file, which is never installed for the agent: '
                             + ', '.join(str(path.relative_to(tree)) for path in exposed))


# --- reading a captured session -----------------------------------------------------------------------------------

def call_input(value):
    """A tool call's input as a dict, whether the session stored an object or a JSON string."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def applications(source, format):
    """Each skill application a parsed session (session.extract) shows: name, kind, evidence. Its own evidence rule per
    host, in DETECTION. Codex applications are inferred from commands that name a skill's SKILL.md."""
    found, seen = [], set()

    def add(name, kind, event, identity=None):
        key = (name, identity or event.get('evidence'))
        if name and key not in seen:
            seen.add(key)
            found.append({'name': name, 'kind': kind, 'evidence': event.get('evidence'),
                          **({'sidechain': True} if event.get('sidechain') else {})})
    for event in source['events']:
        kind = event['kind']
        if format == 'claude' and kind == 'tool_use' and event.get('name') == 'Skill':
            named = call_input(event.get('input')).get('skill')
            if isinstance(named, str):
                add(named.rsplit(':', 1)[-1], 'Skill tool call', event)
        elif format == 'copilot' and kind == 'skill.invoked':
            add(event.get('name'), 'skill.invoked record', event)
        elif format == 'copilot' and kind == 'tool_use' and event.get('name') == 'skill':
            named = call_input(event.get('input')).get('skill')
            if isinstance(named, str):
                add(named, 'skill tool request', event)
        elif format == 'exec' and kind in {'item.started', 'item.completed'} and event.get('item_type') == 'command_execution':
            for name in SKILL_FILE.findall(str(event.get('command') or '')):
                add(name, 'command opening SKILL.md', event, event.get('id'))
        elif format == 'rollout' and kind in {'function_call', 'custom_tool_call'}:
            for name in SKILL_FILE.findall(str(event.get('arguments') or event.get('input') or '')):
                add(name, 'command opening SKILL.md', event, event.get('call_id'))
    return found


def answered(source, format):
    """Whether the session shows the model responding at all: without that, not using the skill shows nothing."""
    for event in source['events']:
        kind = event['kind']
        if kind == 'message' and event.get('role') == 'assistant':
            return True
        if kind in {'tool_use', 'skill.invoked', 'function_call', 'custom_tool_call'}:
            return True
        if format == 'exec' and kind in {'item.started', 'item.completed'} and event.get('item_type') != 'error':
            return True
    return False


def raw_records(path):
    for line, text in enumerate(Path(path).read_text(errors='replace').splitlines(), 1):
        try:
            row = json.loads(text)
        except ValueError:
            continue
        if isinstance(row, dict):
            yield line, row


def message_text(message):
    content = message.get('content') if isinstance(message, dict) else None
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return '\n'.join(block.get('text', '') for block in content if isinstance(block, dict) and isinstance(block.get('text'), str))
    return ''


def listing(path, format):
    """The skill names the host put in front of the model, as its saved records show them; None when they do not.

    Claude Code: the transcript's `skill_listing` attachment. Codex: the `<skills_instructions>` block of the rollout's
    developer message. Copilot CLI: `<available_skills>` in the `system.message` record. Codex's exec stream has none."""
    names, seen = set(), False
    for _, row in raw_records(path):
        kind = row.get('type')
        if format == 'claude' and kind == 'attachment' and isinstance(row.get('attachment'), dict) \
                and row['attachment'].get('type') == 'skill_listing' and isinstance(row['attachment'].get('content'), str):
            seen = True
            names.update(name.rsplit(':', 1)[-1] for name in LISTED_LINE.findall(row['attachment']['content']))
        elif format == 'rollout' and kind == 'response_item' and isinstance(row.get('payload'), dict) \
                and row['payload'].get('role') == 'developer':
            for block in re.findall(r'<skills_instructions>(.*?)</skills_instructions>', message_text(row['payload']), re.S):
                seen = True
                names.update(LISTED_LINE.findall(block))
        elif format == 'copilot' and kind == 'system.message' and isinstance(row.get('data'), dict):
            for block in re.findall(r'<available_skills>(.*?)</available_skills>', str(row['data'].get('content') or ''), re.S):
                seen = True
                names.update(name.strip() for name in COPILOT_LISTED.findall(block))
    return names if seen else None


def slash_commands(path, format):
    """Skills a user ran by name in a Claude Code transcript: the reader drops this text, so it is read here."""
    if format != 'claude':
        return []
    found = []
    for line, row in raw_records(path):
        if row.get('type') == 'user' and not row.get('isMeta'):
            for name in SLASH_COMMAND.findall(message_text(row.get('message'))):
                found.append({'name': name.rsplit(':', 1)[-1], 'kind': 'slash command',
                              'evidence': f'{Path(path).resolve()}:{line}'})
    return found


def session_applications(path, format):
    """Every skill application one saved session shows. Raises ValueError when the session cannot be read."""
    source = extract(Path(path), format)
    return source, applications(source, format) + slash_commands(path, format)


# --- the probe ----------------------------------------------------------------------------------------------------

def run_directory(observation):
    return Path(observation['capture']['workspace']).parent


def stopped_by_limit(observation, host):
    """Whether the host ended the run because the probe's own turn limit was reached."""
    if host != 'claude-code':
        return False
    try:
        text = (run_directory(observation) / 'stdout.txt').read_text(errors='replace')
    except OSError:
        return False
    return any(row.get('type') == 'result' and row.get('subtype') == 'error_max_turns' for row in adapter.records(text))


def decide(observation, name, host):
    """triggered, not_triggered or undecided for one run, with the reason and the first evidence."""
    capture = observation['capture']
    usage = capture.get('usage') or {}
    found = {'attempt': observation.get('attempt'), 'artifacts': str(run_directory(observation)),
             'tokens': observation['cost'].get('tokens'), 'wall_minutes': observation['cost'].get('wall_minutes'),
             'usd': next((entry['usd'] for entry in usage.get('reported', []) if entry.get('source') == 'stdout' and 'usd' in entry), None),
             'host_exit': capture.get('host_exit'), 'listed': None}
    saved = capture.get('saved_session') if host == 'codex' else capture.get('session')
    if saved:
        try:
            names = listing(Path(saved), capture.get('saved_session_format') if host == 'codex' else capture['session_format'])
            found['listed'] = None if names is None else name in names
            found['listed_others'] = sorted(names - {name}) if names is not None else None
        except OSError:
            pass
    if observation.get('unusable'):
        return {**found, 'decision': 'undecided', 'reason': f'the adapter marked the run unusable: {observation["unusable"]}'}
    if not capture.get('session'):
        return {**found, 'decision': 'undecided', 'reason': 'no session was captured'}
    try:
        source, hits = session_applications(Path(capture['session']), capture['session_format'])
    except (ValueError, OSError) as error:
        return {**found, 'decision': 'undecided', 'reason': f'the session could not be read: {error}'}
    hits = [hit for hit in hits if hit['name'] == name]
    if hits:
        return {**found, 'decision': 'triggered', 'reason': hits[0]['kind'], 'evidence': hits[0]['evidence']}
    if not answered(source, capture['session_format']):
        return {**found, 'decision': 'undecided', 'reason': 'the session shows no model response'}
    status = (capture.get('host_exit') or {}).get('status')
    if status == 0:
        return {**found, 'decision': 'not_triggered', 'reason': 'the run ended without using the skill'}
    if stopped_by_limit(observation, host):
        return {**found, 'decision': 'not_triggered', 'reason': 'the turn limit ended the run before the skill was used'}
    return {**found, 'decision': 'undecided',
            'reason': f'the host exited {status} before the run finished, without using the skill up to then'}


def tally(runs):
    counts = {decision: sum(run['decision'] == decision for run in runs) for decision in ('triggered', 'not_triggered', 'undecided')}
    decided = counts['triggered'] + counts['not_triggered']
    return {'total': len(runs), 'decided': decided, **counts,
            'trigger_rate': round(counts['triggered'] / decided, 4) if decided else None}


def summarise(queries):
    """Recall on should-trigger queries and the false-trigger rate on should-not-trigger queries, over decided runs."""
    groups = {'all': queries}
    for split in SPLITS:
        members = [query for query in queries if query.get('split') == split]
        if members:
            groups[split] = members
    unsplit = [query for query in queries if 'split' not in query]
    if unsplit and len(unsplit) < len(queries):
        groups['unsplit'] = unsplit
    summary = {}
    for group, members in groups.items():
        entry = {}
        for should, key, rate in ((True, 'should_trigger', 'recall'), (False, 'should_not_trigger', 'false_trigger_rate')):
            chosen = [query for query in members if query['should_trigger'] is should]
            counts = tally([run for query in chosen for run in query['runs']])
            entry[key] = {'queries': len(chosen), 'runs': counts['total'], 'decided': counts['decided'],
                          'triggered': counts['triggered'], 'undecided': counts['undecided'], rate: counts['trigger_rate']}
        summary[group] = entry
    return summary


def probe(skill, host, queries_path, artifacts, runs=3, siblings=(), fixture=None, binary=None, extra=(), timeout=None,
          turn_limit=None, jobs=1, workspace_root=None, home_root=None, allow_revealing=False, pass_env=(),
          credential_files=(), allow_eval_skill=False, ambient=None, launch=None):
    """Run the probe and return its report. Every refusal is raised before the first run."""
    if host not in adapter.HOSTS:
        raise ValueError(f'host is one of {sorted(adapter.HOSTS)}')
    if type(runs) is not int or runs < 1:
        raise ValueError('--runs is a positive whole number')
    if type(jobs) is not int or jobs < 1:
        raise ValueError('--jobs is a positive whole number')
    if turn_limit is not None and (type(turn_limit) is not int or turn_limit < 0):
        raise ValueError('--turn-limit is a whole number, 0 for none')
    target = skill_identity(skill)
    others = [skill_identity(path) for path in siblings]
    if any(other['name'] == target['name'] for other in others):
        raise ValueError('A sibling skill has the name of the skill under test')
    installed = [Path(found['source']) for found in (target, *others)]
    check_exposure(queries_path, [*installed, *([fixture] if fixture else [])])
    queries = load_queries(queries_path)
    if fixture and adapter.rubric_paths(Path(fixture).expanduser()):
        raise ValueError(f'The fixture {fixture} exposes the eval skill or a rubric')
    ambient = dict(os.environ if ambient is None else ambient)
    adapter.checked_skills(installed, allow_eval_skill)  # the adapter's own refusals, before any run
    adapter.host_environment(host, ambient, pass_env)
    adapter.neutral_workspace(workspace_root, allow_revealing)
    adapter.neutral_workspace(home_root or adapter.home_root_default(ambient), allow_revealing, 'home')
    artifacts = Path(artifacts).expanduser()
    if artifacts.exists() and any(artifacts.iterdir()):
        raise ValueError(f'{artifacts} is not empty: give each probe a new artifacts directory')
    stop, extra = STOP[host], list(extra)
    if stop is None and turn_limit:
        raise ValueError(f'{host} has no turn limit the probe can set: {NO_STOP[host]}')
    if stop and stop['flag'] in extra:
        limit = {'value': extra[extra.index(stop['flag']) + 1] if extra.index(stop['flag']) + 1 < len(extra) else None,
                 'how': f'{stop["flag"]}, given after --', 'evidence': stop['evidence']}
    elif stop and turn_limit != 0:
        value = turn_limit or stop['default']
        extra += [stop['flag'], str(value)]
        limit = {'value': value, 'how': f'{stop["flag"]} {value}', 'evidence': stop['evidence']}
    else:
        limit = {'value': None, 'how': 'none', 'evidence': NO_STOP.get(host, 'turned off with --turn-limit 0')}
    launch = launch or adapter.run
    options = {'fixture': fixture, 'binary': binary, 'extra': extra, 'timeout': timeout, 'workspace_root': workspace_root,
               'allow_revealing': allow_revealing, 'home_root': home_root, 'skills': installed, 'pass_env': pass_env,
               'credential_files': credential_files, 'allow_eval_skill': allow_eval_skill, 'ambient': ambient}

    def one(query, attempt):
        request = {'case_id': query['id'], 'prompt': query['query'], 'context': {}, 'attempt': attempt}
        try:
            observation = launch(request, host, artifacts, **options)
        except (OSError, ValueError) as error:
            return {'attempt': attempt, 'decision': 'undecided', 'reason': f'the adapter failed: {error}', 'tokens': None,
                    'wall_minutes': None, 'usd': None, 'listed': None}
        return {**decide(observation, target['name'], host), 'host_version': observation['capture'].get('host_version')}
    started = time.monotonic()
    work = [(query, attempt) for query in queries for attempt in range(1, runs + 1)]
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        results = list(pool.map(lambda item: one(*item), work))
    elapsed = time.monotonic() - started
    for query in queries:
        query['runs'] = [result for (owner, _), result in zip(work, results) if owner is query]
        query.update({key: value for key, value in tally(query['runs']).items() if key != 'total'})
    every = [run for query in queries for run in query['runs']]
    versions = sorted({run['host_version'] for run in every if run.get('host_version')})
    notes = []
    if host == 'codex' and 'omit_skill_descriptions' not in ' '.join(extra):
        notes.append('Codex listed skills by name and path only (its default): the description could not influence '
                     'triggering. Add `--disable omit_skill_descriptions` after `--` to measure the description.')
    if host == 'codex' and any(f'${target["name"]}' in query['query'] for query in queries):
        notes.append(f'A query names ${target["name"]}: Codex injects an explicitly named skill without a command, '
                     'which this probe cannot see, so those runs read as not triggered.')
    listed = [run['listed'] for run in every]
    if listed.count(False):
        notes.append(f'In {listed.count(False)} run(s) the host did not list the skill at all: check the install before '
                     'reading those runs as a description failure.')
    if any(run['decision'] == 'undecided' for run in every):
        notes.append('Undecided runs are left out of every rate; they are never counted as not triggered.')
    tokens = [run['tokens'] for run in every if run.get('tokens') is not None]
    usd = [run['usd'] for run in every if run.get('usd') is not None]
    return {
        'schema_version': 1, 'kind': 'trigger_probe', 'date': datetime.date.today().isoformat(),
        'skill': target, 'siblings': others, 'host': host, 'host_versions': versions, 'host_arguments': extra,
        'turn_limit': limit, 'detection': DETECTION[host], 'runs_per_query': runs,
        'queries_file': {'path': str(Path(queries_path).expanduser().resolve()), 'sha256': digest(Path(queries_path).expanduser())},
        'isolation': 'A clean home per run with only the listed skills installed: best-case triggering, without the '
                     'competition of your other skills or a long listing.',
        'summary': summarise(queries), 'queries': queries,
        'listing': {'listed': listed.count(True), 'not_listed': listed.count(False), 'unknown': listed.count(None),
                    # What else the host put in front of the model: its own bundled skills compete even in a clean home.
                    'others': sorted({other for run in every for other in run.get('listed_others') or []})},
        'cost': {'runs': len(every), 'tokens': sum(tokens), 'runs_without_tokens': len(every) - len(tokens),
                 'wall_minutes': round(sum(run['wall_minutes'] or 0 for run in every), 3),
                 'probe_minutes': round(elapsed / 60, 3), 'jobs': jobs,
                 **({'usd_estimate': round(sum(usd), 6), 'usd_runs': len(usd)} if usd else {})},
        'notes': notes}


def percent(value):
    return '-' if value is None else f'{value * 100:.0f}%'


def cell(text):
    return ' '.join(str(text).split()).replace('|', '\\|')


def probe_markdown(report):
    skill, cost = report['skill'], report['cost']
    lines = [f'# Trigger probe: {skill["name"]} on {report["host"]}', '',
             f'- Date: {report["date"]}; host version: {", ".join(report["host_versions"]) or "unknown"}',
             f'- Runs per query: {report["runs_per_query"]}; turn limit: {report["turn_limit"]["how"]}',
             f'- Siblings installed: {", ".join(other["name"] for other in report["siblings"]) or "none"}',
             f'- Detection: {report["detection"]["rule"]} {report["detection"]["level"]}',
             f'- {report["isolation"]}', '',
             '| Group | Should trigger: recall | Triggered / decided | Undecided | Should not: false triggers | Triggered / decided | Undecided |',
             '|---|---|---|---|---|---|---|']
    for group, entry in report['summary'].items():
        should, should_not = entry['should_trigger'], entry['should_not_trigger']
        lines.append(f'| {group} | {percent(should["recall"])} | {should["triggered"]} / {should["decided"]} | {should["undecided"]} '
                     f'| {percent(should_not["false_trigger_rate"])} | {should_not["triggered"]} / {should_not["decided"]} '
                     f'| {should_not["undecided"]} |')
    lines += ['', '| Query | Split | Should trigger | Trigger rate | Triggered / decided | Undecided | Query text |',
              '|---|---|---|---|---|---|---|']
    for query in report['queries']:
        lines.append(f'| {cell(query["id"])} | {query.get("split", "-")} | {"yes" if query["should_trigger"] else "no"} '
                     f'| {percent(query["trigger_rate"])} | {query["triggered"]} / {query["decided"]} | {query["undecided"]} '
                     f'| {cell(query["query"])} |')
    listing = report['listing']
    lines += ['', f'Listed by the host in {listing["listed"]} run(s), not listed in {listing["not_listed"]}, unknown in {listing["unknown"]}. '
              f'Other skills the host listed: {", ".join(listing["others"]) or "none seen"}.',
              f'Cost: {cost["runs"]} runs, {cost["tokens"]} tokens ({cost["runs_without_tokens"]} run(s) recorded none), '
              f'{cost["wall_minutes"]} minutes of host time, {cost["probe_minutes"]} minutes elapsed with {cost["jobs"]} job(s)'
              + (f', about ${cost["usd_estimate"]} by the host\'s own estimate over {cost["usd_runs"]} run(s)' if 'usd_estimate' in cost else '')
              + '.']
    lines += ['', *(f'- {note}' for note in report['notes'])] if report['notes'] else []
    return '\n'.join(lines) + '\n'


# --- the cost screen ----------------------------------------------------------------------------------------------

def skill_directories(roots):
    """Every skill directory under the paths given: the path itself when it holds SKILL.md, else each directory below
    it that does. Symbolic links to directories are not followed, and a skill's own folders are not searched."""
    found = []
    for root in roots:
        root = Path(root).expanduser().resolve()
        if not root.is_dir():
            raise ValueError(f'Not a directory: {root}')
        if (root / 'SKILL.md').is_file():
            found.append(root)
            continue
        for current, folders, files in os.walk(root):
            folders[:] = sorted(folder for folder in folders if folder not in {'.git', 'node_modules', '__pycache__'})
            if 'SKILL.md' in files:
                found.append(Path(current))
                folders[:] = []
    return list(dict.fromkeys(found))


def bundled_files(path):
    counts = {'references': 0, 'scripts': 0, 'assets': 0, 'other': 0}
    for current, folders, files in os.walk(path):
        folders[:] = [folder for folder in folders if folder not in {'__pycache__', '.git'}]
        top = Path(current).relative_to(path).parts[:1]
        for name in files:
            if not top and name == 'SKILL.md':
                continue
            counts[top[0] if top and top[0] in counts else 'other'] += 1
    return counts


def size(text):
    return {'chars': len(text), 'tokens': approximate_tokens(len(text))}


def screen_skill(path):
    """One skill's always-on listing entry per host, its body and its bundled files. Reads; runs nothing."""
    fields, body, problems = frontmatter((path / 'SKILL.md').read_text(errors='replace'))
    name = fields.get('name') or path.name
    description, when = fields.get('description') or '', fields.get('when_to_use') or ''
    claude_text = ' '.join(part for part in (description, when) if part)
    entries = {
        # Entry shapes as the hosts' records show them; the token counts are characters / 4.
        'claude-code': f'- {name}: {claude_text[:LIMITS["claude-code"]["entry_chars"]]}',
        'codex': f'- {name}: (file: r0/{name}/SKILL.md)',
        'codex_with_descriptions': f'- {name}: {description} (file: r0/{name}/SKILL.md)',
        'github-copilot': f'<skill>\n  <name>{name}</name>\n  <description>{description}</description>\n  <location>user</location>\n</skill>',
    }
    flags = list(problems)
    if not description:
        flags.append('no description: Codex refuses the skill, and no host can match a prompt to it')
    if name != path.name:
        flags.append(f'front matter names {name!r}, the directory is {path.name!r}')
    if len(claude_text) > LIMITS['claude-code']['entry_chars']:
        flags.append(f'Claude Code: description and when_to_use are {len(claude_text)} characters, cut at 1,536')
    if len(description) > LIMITS['github-copilot']['description_chars']:
        flags.append(f'Copilot CLI: description is {len(description)} characters, over the 1,024 limit')
    if len(name) > LIMITS['github-copilot']['name_chars']:
        flags.append(f'Codex and Copilot CLI: name is {len(name)} characters, over the 64 limit')
    marked = str(fields.get('disable-model-invocation', '')).lower() == 'true'
    policy = path / 'agents/openai.yaml'
    implicit_off = policy.is_file() and bool(re.search(r'^\s+allow_implicit_invocation:\s*false\s*(?:#.*)?$',
                                                        policy.read_text(errors='replace'), re.M))
    # Which hosts put the entry in front of the model. See EXPLICIT_ONLY for the evidence.
    listed = {'claude-code': not marked, 'codex': not implicit_off, 'codex_with_descriptions': not implicit_off,
              'github-copilot': not marked}
    if marked and not implicit_off:
        flags.append('explicit-only for Claude Code and Copilot CLI, but Codex still lists it: Codex ignores the front '
                     'matter mark and reads policy.allow_implicit_invocation: false in agents/openai.yaml')
    if implicit_off and not marked:
        flags.append('explicit-only for Codex only: Claude Code and Copilot CLI read disable-model-invocation in SKILL.md')
    return {'name': name, 'path': str(path), 'description_chars': len(description), 'when_to_use_chars': len(when),
            'explicit_only': {'skill_md': marked, 'codex_policy': implicit_off},
            'always_on': {host: {**size(entry), 'listed': listed[host]} for host, entry in entries.items()},
            'body': {'lines': len(body.splitlines()), **size(body)}, 'files': bundled_files(path), 'flags': flags}


def screen(roots, sessions=()):
    """The screen report for the skills under `roots`, with application counts from the (format, path) sessions given."""
    skills = [screen_skill(path) for path in skill_directories(roots)]
    names = [skill['name'] for skill in skills]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    read, counted, outside = [], {}, {}
    for format, path in sessions:
        if format not in FORMATS:
            raise ValueError(f'session format is one of {sorted(FORMATS)}')
        path = Path(path).expanduser().resolve()
        try:
            _, found = session_applications(path, format)
        except (ValueError, OSError) as error:
            read.append({'path': str(path), 'format': format, 'read': False, 'error': str(error)})
            continue
        read.append({'path': str(path), 'format': format, 'read': True, 'applications': len(found)})
        for name in {hit['name'] for hit in found}:
            target = counted if name in names else outside
            entry = target.setdefault(name, {'sessions': 0, 'applications': 0, 'formats': set()})
            entry['sessions'] += 1
            entry['formats'].add(format)
        for hit in found:
            (counted if hit['name'] in names else outside)[hit['name']]['applications'] += 1
    for skill in skills:
        if sessions:
            entry = counted.get(skill['name'], {'sessions': 0, 'applications': 0, 'formats': set()})
            skill['applied'] = {**entry, 'formats': sorted(entry['formats'])}
    skills.sort(key=lambda skill: (-skill['always_on']['claude-code']['listed'], -skill['always_on']['claude-code']['chars'], skill['name']))
    totals = {}
    for host in ('claude-code', 'codex', 'codex_with_descriptions', 'github-copilot'):
        listed = [skill['always_on'][host] for skill in skills if skill['always_on'][host]['listed']]
        totals[host] = {'skills': len(skills), 'listed': len(listed), 'chars': sum(entry['chars'] for entry in listed),
                        'tokens': sum(entry['tokens'] for entry in listed)}
    totals['bodies'] = {'chars': sum(skill['body']['chars'] for skill in skills), 'tokens': sum(skill['body']['tokens'] for skill in skills)}
    usable = [entry for entry in read if entry['read']]
    report = {'schema_version': 1, 'kind': 'skill_screen', 'date': datetime.date.today().isoformat(),
              'roots': [str(Path(root).expanduser().resolve()) for root in roots],
              'token_estimate': f'characters / {CHARS_PER_TOKEN}, rounded up: an approximation, not any host\'s tokenizer',
              'entry_shapes': 'Claude Code `- name: description when_to_use` (cut at 1,536); Codex `- name: (file: '
                              'r0/name/SKILL.md)` by default, with the description when descriptions are on; Copilot CLI '
                              'an XML <skill> block with name, description and location. Host framing text is not counted.',
              'limits': LIMITS, 'totals': totals, 'skills': skills, 'duplicate_names': duplicates,
              'notes': ['Ranks candidates for a with/without comparison; recommends nothing on its own.',
                        'Totals count only the skills a host lists (see explicit_only_evidence). A host can also drop '
                        'descriptions when its listing budget is full, which these totals do not model.'],
              'explicit_only_evidence': EXPLICIT_ONLY}
    if sessions:
        report['sessions'] = read
        report['never_applied'] = sorted(skill['name'] for skill in skills if not skill['applied']['sessions'])
        report['applied_outside_set'] = {name: {**entry, 'formats': sorted(entry['formats'])} for name, entry in sorted(outside.items())}
        report['notes'].append(f'Application counts come from the {len(usable)} session(s) read and are only as complete '
                               'as they are. Claude Code: Skill tool calls and /name commands; Copilot CLI: skill.invoked '
                               'records and skill tool requests; Codex: commands that open a SKILL.md (inferred). A skill '
                               'never applied here may be applied in sessions not given; one applied may not help.')
    return report


def screen_markdown(report):
    applied = 'sessions' in report
    lines = [f'# Skill cost screen, {report["date"]}', '',
             f'Tokens are {report["token_estimate"]}. Sorted by Claude Code always-on cost; skills it does not list come last.', '',
             '| Skill | Description chars | Claude Code ~tokens | Codex ~tokens (default / with descriptions) | Copilot CLI ~tokens '
             '| Body lines | Body ~tokens | References | Scripts |' + (' Applied in sessions |' if applied else '') + ' Flags |',
             '|---|---|---|---|---|---|---|---|---|' + ('---|' if applied else '') + '---|']
    for skill in report['skills']:
        cost, files = skill['always_on'], skill['files']
        shown = {host: entry['tokens'] if entry['listed'] else 'not listed' for host, entry in cost.items()}
        lines.append(f'| {cell(skill["name"])} | {skill["description_chars"]} | {shown["claude-code"]} '
                     f'| {shown["codex"]} / {shown["codex_with_descriptions"]} | {shown["github-copilot"]} '
                     f'| {skill["body"]["lines"]} | {skill["body"]["tokens"]} | {files["references"]} | {files["scripts"]} |'
                     + (f' {skill["applied"]["sessions"]} |' if applied else '') + f' {cell("; ".join(skill["flags"])) or "-"} |')
    totals = report['totals']
    lines += ['', f'Always-on totals for {totals["claude-code"]["skills"]} skills, counting only those each host lists: '
              f'Claude Code ~{totals["claude-code"]["tokens"]} tokens for {totals["claude-code"]["listed"]} '
              f'({totals["claude-code"]["chars"]} characters); Codex ~{totals["codex"]["tokens"]} by default, '
              f'~{totals["codex_with_descriptions"]["tokens"]} with descriptions, for {totals["codex"]["listed"]}; '
              f'Copilot CLI ~{totals["github-copilot"]["tokens"]} for {totals["github-copilot"]["listed"]}. '
              f'Bodies, loaded only on use: ~{totals["bodies"]["tokens"]} tokens.', '']
    lines += [f'- {host}: {limit["text"]} {limit["evidence"]}' for host, limit in report['limits'].items()]
    lines += [f'- {host}, explicit-only: {text}' for host, text in report['explicit_only_evidence'].items()]
    if report['duplicate_names']:
        lines.append(f'- Names used by more than one skill: {", ".join(report["duplicate_names"])}')
    if applied:
        lines.append(f'- Never applied in the sessions given: {", ".join(report["never_applied"]) or "none"}')
    lines += [f'- {note}' for note in report['notes']]
    return '\n'.join(lines) + '\n'


# --- command line -------------------------------------------------------------------------------------------------

def write(report, output, markdown, render):
    output = Path(output).expanduser()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + '\n')
    markdown = Path(markdown).expanduser() if markdown else output.with_suffix('.md')
    markdown.write_text(render(report))
    return output, markdown


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    extra = argv[argv.index('--') + 1:] if '--' in argv else []
    argv = argv[:argv.index('--')] if '--' in argv else argv
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    run = commands.add_parser('probe', help='Measure triggering for one skill on one host; host arguments go after --')
    run.add_argument('--skill', type=Path, required=True, help='The skill directory under test (it holds SKILL.md)')
    run.add_argument('--host', choices=sorted(adapter.HOSTS), required=True)
    run.add_argument('--queries', type=Path, required=True, help='Query file: JSON or JSON Lines; see references/triggering.md')
    run.add_argument('--artifacts', type=Path, required=True, help='A new directory for every run\'s capture')
    run.add_argument('--output', type=Path, required=True, help='Report JSON; the Markdown goes beside it unless --markdown')
    run.add_argument('--markdown', type=Path)
    run.add_argument('--runs', type=int, default=3, help='Runs per query (default 3)')
    run.add_argument('--sibling', type=Path, action='append', default=[], help='Another skill to install beside it; repeat')
    run.add_argument('--fixture', type=Path, help='A prepared project each run works in')
    run.add_argument('--turn-limit', type=int, help='Turns before the host stops; Claude Code only, default 1; 0 for none')
    run.add_argument('--jobs', type=int, default=1, help='Runs at once (default 1)')
    run.add_argument('--bin', help='Host CLI executable, when not on PATH under its usual name')
    run.add_argument('--timeout', type=float, help='Seconds per run; a run that times out is undecided')
    run.add_argument('--workspace-root', type=Path)
    run.add_argument('--home-root', type=Path)
    run.add_argument('--allow-revealing-path', action='store_true')
    run.add_argument('--pass-env', action='append', default=[], metavar='NAME')
    run.add_argument('--credential-file', type=Path, action='append', default=[])
    run.add_argument('--allow-eval-skill', action='store_true')
    look = commands.add_parser('screen', help='Rank skills by always-on cost; count applications in sessions you pass')
    look.add_argument('--skills', type=Path, action='append', required=True,
                      help='A skill directory, or a folder searched for them; repeat')
    look.add_argument('--session', nargs=2, action='append', default=[], metavar=('FORMAT', 'PATH'),
                      help=f'A saved session to count applications in; FORMAT is one of {", ".join(sorted(FORMATS))}; repeat')
    look.add_argument('--output', type=Path, required=True)
    look.add_argument('--markdown', type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == 'probe':
            report = probe(args.skill, args.host, args.queries, args.artifacts, args.runs, args.sibling, args.fixture, args.bin,
                           extra, args.timeout, args.turn_limit, args.jobs, args.workspace_root, args.home_root,
                           args.allow_revealing_path, args.pass_env, args.credential_file, args.allow_eval_skill)
            paths = write(report, args.output, args.markdown, probe_markdown)
        else:
            if extra:
                raise ValueError('screen takes no host arguments')
            report = screen(args.skills, [tuple(pair) for pair in args.session])
            paths = write(report, args.output, args.markdown, screen_markdown)
    except (ValueError, OSError) as error:
        parser.exit(2, f'{error}\n')
    print('\n'.join(str(path) for path in paths))


if __name__ == '__main__':
    main()
