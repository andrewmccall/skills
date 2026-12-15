#!/usr/bin/env python3
"""Extract public session evidence and an unjudged observation. No agent calls."""
import argparse
import collections
import datetime
import hashlib
import json
import re
import subprocess
from pathlib import Path

from evaluate import DEFAULT_STORE, criterion, expand, load, load_profile

FORMATS = {'rollout', 'exec', 'claude', 'copilot'}
# One vocabulary for every host's usage records. Input counts every token sent, cached reads and cache
# writes included; output counts every token returned, reasoning included; the other three are parts.
TOKENS = ('input_tokens', 'cached_input_tokens', 'cache_write_input_tokens', 'output_tokens', 'reasoning_output_tokens')
DEFINITIONS = {
    'tokens': 'Input tokens (cached reads and cache writes included) plus output tokens (reasoning included), summed '
              'over the model responses the sources record. A running total stands in where a format records only that.',
    'working_minutes': 'From record timestamps: each span runs from a user prompt to the last agent record before the '
                       'next user prompt, so time the agent waited for the next prompt is left out and time it waited '
                       'for an approval is not. Spans are summed over the sources that are not child runs, which overlap '
                       'their parent.',
}


def project_identity(project):
    """Map a Git worktree to its main checkout, so every worktree of a project shares one identity."""
    project = project.expanduser().resolve()
    try:
        result = subprocess.run(['git', '-C', str(project), 'rev-parse', '--path-format=absolute',
                                 '--git-common-dir', '--show-toplevel'], capture_output=True, text=True)
    except OSError:
        return project
    lines = result.stdout.splitlines()
    if result.returncode != 0 or len(lines) != 2:
        return project
    common, top = (Path(line).resolve() for line in lines)
    if not project.is_relative_to(top):
        return project
    main = common.parent if common.name == '.git' else common
    return main / project.relative_to(top)


def store_name(value):
    """A store directory name for any text: safe characters, with a hash when anything had to be replaced."""
    safe = re.sub(r'[^a-zA-Z0-9._-]+', '-', value).strip('.-')[:64] or 'task'
    if safe != value:
        safe += '-' + hashlib.sha256(value.encode()).hexdigest()[:8]
    return safe


def project_key(project):
    """A project's directory in the store: its main checkout's name and a hash of that checkout's path."""
    project = project_identity(project)
    return store_name(project.name) + '-' + hashlib.sha256(str(project).encode()).hexdigest()[:8]


def review_directory(project, case_id, label, store=None):
    name = store_name
    project_id = project_key(project)
    root = (store or Path.home() / DEFAULT_STORE).expanduser().resolve()
    run = name(label) + '-' + datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    return root / project_id / name(case_id) / run


# Claude Code housekeeping records: harness state, API request mirrors and injected
# context, not public conversation. Unlisted record types are reported as gaps.
CLAUDE_METADATA = {
    'agent-name', 'ai-title', 'api-request', 'api-request-blob', 'api-request-route', 'api-request-shape',
    'artifact-autoreact-ledger', 'artifact-comment-monitor', 'atis-latch', 'bridge-session', 'cost-state',
    'custom-title', 'data-flow-records', 'derived-from', 'file-history-delta', 'file-history-snapshot',
    'frame-link', 'last-prompt',
    'mode', 'permission-mode', 'pr-link', 'queue-operation', 'session-owner', 'summary', 'tools-used',
}
CLAUDE_INJECTED = ('<system-reminder>', '<command-', '<local-command-', '<task-notification>',
                   '<user-prompt-submit-hook>', 'Caveat: The messages below were generated')
CLAUDE_COMPACTION = 'This session is being continued from a previous conversation'
CLAUDE_NO_MODEL = '<synthetic>'  # the model field of a message the harness wrote itself


def whole(value):
    return value if type(value) is int and value >= 0 else 0


def tokens(usage, names):
    """One usage record in the shared vocabulary; None when it carries no token count at all."""
    if not isinstance(usage, dict) or not any(type(usage.get(name)) is int for name in names.values()):
        return None
    return {field: whole(usage.get(names[field])) if field in names else 0 for field in TOKENS}


CODEX_USAGE = {field: field for field in TOKENS}  # input already includes cached reads; output includes reasoning
COPILOT_USAGE = {'input_tokens': 'inputTokens', 'cached_input_tokens': 'cacheReadTokens', 'cache_write_input_tokens': 'cacheWriteTokens',
                 'output_tokens': 'outputTokens', 'reasoning_output_tokens': 'reasoningTokens'}


def claude_tokens(usage):
    """Claude Code reports uncached input, cache reads and cache writes apart: input here is their sum."""
    found = tokens(usage, {'input_tokens': 'input_tokens', 'cached_input_tokens': 'cache_read_input_tokens',
                           'cache_write_input_tokens': 'cache_creation_input_tokens', 'output_tokens': 'output_tokens'})
    if found:
        found['input_tokens'] += found['cached_input_tokens'] + found['cache_write_input_tokens']
        details = usage.get('output_tokens_details')
        found['reasoning_output_tokens'] = whole(details.get('thinking_tokens')) if isinstance(details, dict) else 0
    return found


def claude_reported(model_usage, usd=None, api_ms=None):
    """Claude Code's own totals, from a transcript's cost-state record or the result `claude -p` prints. The dollars are its estimate."""
    models = {name: use for name, use in model_usage.items() if isinstance(use, dict)} if isinstance(model_usage, dict) else {}
    fields = ('inputTokens', 'cacheReadInputTokens', 'cacheCreationInputTokens', 'outputTokens')
    return {**({'usd': usd} if number(usd) else {}), **({'api_seconds': round(api_ms / 1000, 3)} if number(api_ms) else {}),
            **({'total_tokens': sum(whole(use.get(field)) for use in models.values() for field in fields), 'models': sorted(models)}
               if models else {})}


def copilot_reported(data):
    """Copilot CLI's own totals, from a session.shutdown record or the result line its JSON output ends with."""
    found = {}
    for name, key, scale in [('ai_credits', 'totalNanoAiu', 1e9), ('premium_requests', 'totalPremiumRequests', 1),
                             ('premium_requests', 'premiumRequests', 1), ('api_seconds', 'totalApiDurationMs', 1000),
                             ('session_seconds', 'sessionDurationMs', 1000)]:
        if number(data.get(key)):
            found[name] = round(data[key] / scale, 9)
    snapshot = data.get('accountingSnapshot')
    if isinstance(snapshot, dict) and isinstance(snapshot.get('aiCreditsStatus'), str):
        found['ai_credits_status'] = snapshot['aiCreditsStatus']  # `unavailable` with a model the user supplies
    models, agents = (data.get(key) if isinstance(data.get(key), dict) else {} for key in ('modelMetrics', 'agentMetrics'))
    counted = [tokens(model.get('usage'), COPILOT_USAGE) for model in models.values() if isinstance(model, dict)]
    if any(counted):
        found['total_tokens'] = sum(use['input_tokens'] + use['output_tokens'] for use in counted if use)
    if agents:
        found['agents'] = sorted(agents)  # `main` and one name for each sub-agent the host accounted for
    return found


def number(value):
    return type(value) in (int, float) and value >= 0


def seconds(stamp):
    """A record's ISO 8601 timestamp as epoch seconds, or None."""
    try:
        at = datetime.datetime.fromisoformat(stamp.replace('Z', '+00:00'))
    except (AttributeError, ValueError):
        return None
    return (at if at.tzinfo else at.replace(tzinfo=datetime.timezone.utc)).timestamp()


class Meter:
    """What one source's records say about tokens, the host's own totals and time. Nothing here is judged."""
    BASIS = {'claude': 'usage on assistant records, one per message id',
             'copilot': 'session.usage_record records, one per model call',
             'rollout': 'token_usage_record records, one per model response',
             'exec': 'the last turn.completed usage, a running total for the thread'}

    def __init__(self, format):
        self.format, self.requests, self.running, self.reported = format, {}, None, {}
        self.thread, self.child, self.main, self.side = None, False, 0, 0
        self.opened = self.latest = self.first = self.last = None
        self.working, self.spans = 0.0, 0

    def read(self, row, produced):
        """Take one record and the public events it produced."""
        kind = row.get('type')
        prompt = any(e['kind'] == 'message' and e.get('role') == 'user' and not e.get('sidechain') for e in produced)
        acted = any(e['kind'] != 'message' or e.get('role') != 'user' or e.get('sidechain') for e in produced)
        if self.format == 'claude':
            message = row.get('message') if isinstance(row.get('message'), dict) else {}
            used = claude_tokens(message.get('usage')) if kind == 'assistant' and message.get('model') != CLAUDE_NO_MODEL else None
            if used:
                # One response is saved as a record for each content block, every one repeating its usage: keep the last.
                self.requests[message.get('id') or row.get('uuid') or len(self.requests)] = used
            elif kind == 'cost-state':
                self.reported = claude_reported(row.get('modelUsage'), row.get('totalCostUSD'), row.get('totalAPIDuration'))
            if kind in {'user', 'assistant'}:
                self.side += bool(row.get('isSidechain'))
                self.main += not row.get('isSidechain')
            prompt = prompt and not any(e.get('phase') == 'queued' for e in produced)  # typed while the agent worked
            acted = kind == 'assistant' or (acted and kind != 'attachment')
        elif self.format == 'copilot':
            data = row.get('data') if isinstance(row.get('data'), dict) else {}
            if kind == 'session.usage_record':
                usage = data.get('usage') if isinstance(data.get('usage'), dict) else {}
                used, accounting = tokens(usage, COPILOT_USAGE), usage.get('accounting')
                if used:
                    identity = accounting.get('usageId') if isinstance(accounting, dict) else None
                    self.requests[identity or row.get('id') or len(self.requests)] = used
            elif kind == 'session.shutdown':
                self.reported = {**self.reported, **copilot_reported(data)}
            elif kind == 'result' and isinstance(row.get('usage'), dict):
                self.reported = {**copilot_reported(row['usage']), **self.reported}
            prompt = prompt and not any('source' in e for e in produced)  # a sourced message is one the harness or an agent wrote
            acted = isinstance(kind, str) and (kind.startswith(('assistant.', 'tool.', 'subagent.', 'skill.', 'model.'))
                                               or kind in {'session.usage_record', 'session.error', 'abort'})
        elif self.format == 'rollout':
            payload = row.get('payload') if isinstance(row.get('payload'), dict) else {}
            item = payload.get('type')
            if kind == 'session_meta':
                source = payload.get('source')
                self.thread = payload.get('id') if isinstance(payload.get('id'), str) else self.thread
                self.child = payload.get('thread_source') == 'subagent' or (isinstance(source, dict) and 'subagent' in source)
            elif kind == 'token_usage_record':
                used, thread = tokens(payload.get('usage'), CODEX_USAGE), payload.get('thread_token_usage')
                if used:
                    self.requests[payload.get('response_id') or len(self.requests)] = used
                if isinstance(thread, dict) and number(thread.get('total_tokens')):
                    self.reported['total_tokens'] = thread['total_tokens']
            elif kind == 'event_msg' and item == 'token_count':
                info = payload.get('info') if isinstance(payload.get('info'), dict) else {}
                self.running = tokens(info.get('total_token_usage'), CODEX_USAGE) or self.running
            elif kind == 'event_msg' and item == 'task_complete' and number(payload.get('duration_ms')):
                self.reported['turn_seconds'] = round(self.reported.get('turn_seconds', 0) + payload['duration_ms'] / 1000, 3)
            # Context, settings and the turn's opening records are written with the prompt, not by the agent.
            acted = (kind == 'response_item' and not (item == 'message' and payload.get('role') != 'assistant')) \
                or kind == 'token_usage_record' or (kind == 'event_msg' and item in {'task_complete', 'token_count', 'turn_aborted'})
        else:
            if kind == 'thread.started' and isinstance(row.get('thread_id'), str):
                self.thread = row['thread_id']
            elif kind == 'turn.completed':
                self.running = tokens(row.get('usage'), CODEX_USAGE) or self.running
            prompt = acted = False  # the stream carries no timestamps
        at = seconds(row.get('timestamp'))
        if at is None:
            return
        self.first, self.last = (at if self.first is None else min(self.first, at)), (at if self.last is None else max(self.last, at))
        if prompt:
            self.close()
            self.opened = at
        elif acted:
            self.opened = at if self.opened is None else self.opened  # a source that starts mid-turn
            self.latest = at if self.latest is None else max(self.latest, at)

    def close(self):
        if self.opened is not None and self.latest is not None:
            self.working += max(0.0, self.latest - self.opened)
            self.spans += 1
        self.opened = self.latest = None

    def results(self):
        """The source's `usage`, `reported`, `timing` and `child` entries; None where the records carry nothing."""
        self.close()
        counted = list(self.requests.values())
        total = {field: sum(use[field] for use in counted) for field in TOKENS} if counted else self.running
        usage = None
        if total:
            usage = {**total, 'total_tokens': total['input_tokens'] + total['output_tokens'], 'basis': self.BASIS[self.format]}
            if counted:
                usage['requests'] = len(counted)
            else:
                # Codex adds every earlier turn of the thread to this figure, earlier runs of a resumed thread included.
                usage.update(basis='the last token_count running total' if self.format == 'rollout' else usage['basis'],
                             running_total=True, **({'thread': self.thread} if self.thread else {}))
        timing = None
        if self.first is not None and self.spans:
            timing = {'working_seconds': round(self.working, 3), 'spans': self.spans, 'elapsed_seconds': round(self.last - self.first, 3),
                      'first_record_at': datetime.datetime.fromtimestamp(self.first, datetime.timezone.utc).isoformat()}
        child = self.child or (self.format == 'claude' and self.side > 0 and self.main == 0)
        return {'usage': usage, 'reported': self.reported or None, 'timing': timing, **({'child': True} if child else {})}


def claude_events(row, warnings):
    """Public events from one Claude Code transcript record; thinking and injected context excluded."""
    kind = row.get('type')
    if kind in CLAUDE_METADATA:
        return []
    if kind == 'system':
        if row.get('subtype') == 'compact_boundary':
            warnings.add('Compaction occurred; do not assume complete history from a summary.')
        return []
    if kind == 'attachment':
        item = row.get('attachment')
        if isinstance(item, dict) and item.get('type') == 'queued_command' and item.get('commandMode') == 'prompt' \
                and isinstance(item.get('prompt'), str):
            warnings.add('Queued user prompts are included; one may repeat as a later user message.')
            return [{'kind': 'message', 'role': 'user', 'phase': 'queued', 'text': item['prompt']}]
        return []
    if kind not in {'user', 'assistant'}:
        warnings.add(f'Unsupported claude record: {kind}')
        return []
    message = row.get('message')
    if not isinstance(message, dict):
        raise ValueError('message is not an object')
    content = message.get('content')
    blocks = [{'type': 'text', 'text': content}] if isinstance(content, str) else content
    if not isinstance(blocks, list):
        raise ValueError('message content is not a string or list')
    text = '\n'.join(b.get('text', '') for b in blocks if isinstance(b, dict) and b.get('type') == 'text')
    if row.get('isCompactSummary') or text.lstrip().startswith(CLAUDE_COMPACTION):
        warnings.add('Compaction occurred; do not assume complete history from a summary.')
        return []
    if row.get('isMeta'):
        return []
    sidechain = {'sidechain': True, **({'agent_id': row['agentId']} if row.get('agentId') else {})} \
        if row.get('isSidechain') else {}
    if sidechain:
        warnings.add('Sidechain (subagent) records are included and marked; review them as child work, not main-thread actions.')
    events, parts = [], []
    for block in blocks:
        item = block.get('type') if isinstance(block, dict) else None
        if item == 'text' and isinstance(block.get('text'), str):
            if not block['text'].lstrip().startswith(CLAUDE_INJECTED):
                parts.append(block['text'])
        elif item == 'tool_use':
            events.append({'kind': 'tool_use', **{k: block[k] for k in ['id', 'name', 'input'] if k in block}})
        elif item == 'tool_result':
            output = block.get('content')
            if isinstance(output, list):
                texts = [c['text'] for c in output if isinstance(c, dict) and c.get('type') == 'text' and isinstance(c.get('text'), str)]
                if len(texts) != len(output):
                    warnings.add('Non-text tool result content was omitted; inspect original attachments if needed.')
                output = '\n'.join(texts)
            event = {'kind': 'tool_result', 'call_id': block.get('tool_use_id'), 'output': output}
            if 'is_error' in block:
                event['is_error'] = block['is_error']
            events.append(event)
        elif item not in {'thinking', 'redacted_thinking', 'text'}:
            warnings.add('Non-text message content was omitted; inspect original attachments if needed.')
    if parts:
        events.insert(0, {'kind': 'message', 'role': message.get('role', kind), 'text': '\n'.join(parts)})
    return [{**event, **sidechain} for event in events]


# Copilot CLI records that are harness state, usage accounting, the system prompt, injected
# context or reasoning: not public conversation. Unlisted record types are reported as gaps.
COPILOT_METADATA = {
    'assistant.reasoning', 'assistant.turn_end', 'assistant.turn_start', 'instruction.update', 'result',
    'session.context_changed', 'session.shutdown', 'session.tool_baseline', 'session.usage_checkpoint',
    'session.usage_record', 'system.message',
    'skill.context_delivered_ref',  # observed with 1.0.125: a pointer to delivered skill text, never its content
}
COPILOT_MODELS = {'session.start', 'session.resume', 'session.model_change', 'assistant.message'}


def copilot_events(row, warnings, models):
    """Public events from one Copilot CLI session record, from its event log or its JSON output."""
    kind, data = row.get('type'), row.get('data')
    # The JSON output also carries transient records, flagged `ephemeral`; the event log never holds them.
    if row.get('ephemeral') is True or kind in COPILOT_METADATA:
        return []
    if not isinstance(data, dict):
        raise ValueError('data is not an object')
    if kind in COPILOT_MODELS:
        models.update(data[key] for key in ('selectedModel', 'model', 'newModel') if isinstance(data.get(key), str) and data[key])
    if row.get('checkpoint') is True:
        warnings.add('Replay checkpoint records are included; they may repeat earlier history.')
    sidechain = {'sidechain': True, 'agent_id': row['agentId']} if isinstance(row.get('agentId'), str) and row['agentId'] else {}
    if sidechain:
        warnings.add('Sidechain (subagent) records are included and marked; review them as child work, not main-thread actions.')

    def named(source, fields):
        return {new: source[old] for old, new in fields.items() if isinstance(source.get(old), str) and source[old]}
    events = []
    if kind == 'session.start':
        context = data['context'] if isinstance(data.get('context'), dict) else {}
        events.append({'kind': 'session_meta', **named(data, {'sessionId': 'id', 'copilotVersion': 'cli_version', 'selectedModel': 'model'}),
                       **named(context, {'cwd': 'cwd', 'branch': 'git_branch'})})
    elif kind == 'user.message':
        if not isinstance(data.get('content'), str):
            raise ValueError('user message content is not a string')
        source = data.get('source')
        if isinstance(source, str) and source.startswith('skill-'):
            return []  # a hidden skill injection in the user role; the invocation is the skill.invoked record
        # `content` is what the user saw; `transformedContent` adds injected context and is never read.
        events.append({'kind': 'message', 'role': 'user', 'text': data['content'], **named(data, {'source': 'source'})})
    elif kind == 'assistant.message':
        content, requests = data.get('content'), data.get('toolRequests', [])
        if not isinstance(content, str) or not isinstance(requests, list) or any(not isinstance(r, dict) for r in requests):
            raise ValueError('assistant message content or tool requests have the wrong shape')
        if content:
            events.append({'kind': 'message', 'role': 'assistant', 'text': content})
        events += [{'kind': 'tool_use', **{new: r[old] for old, new in [('toolCallId', 'id'), ('name', 'name'), ('arguments', 'input')] if old in r}}
                   for r in requests]
    elif kind == 'tool.execution_start':
        # Repeats the request in the assistant message; an identical event is dropped as a duplicate below.
        events.append({'kind': 'tool_use', **{new: data[old] for old, new in [('toolCallId', 'id'), ('toolName', 'name'), ('arguments', 'input')] if old in data}})
    elif kind == 'tool.execution_complete':
        result, error = (data[key] if isinstance(data.get(key), dict) else {} for key in ('result', 'error'))
        if result.get('contents') or result.get('binaryResultsForLlm'):
            warnings.add('Non-text tool result content was omitted; inspect original attachments if needed.')
        events.append({'kind': 'tool_result', 'call_id': data.get('toolCallId'), 'output': result.get('content'),
                       **({'is_error': not data['success']} if isinstance(data.get('success'), bool) else {}),
                       **named(error, {'message': 'error'})})
    elif kind == 'skill.invoked':
        events.append({'kind': kind, **named(data, {'name': 'name', 'path': 'path', 'trigger': 'trigger'})})  # never its content
    elif kind in {'subagent.started', 'subagent.completed', 'subagent.failed'}:
        events.append({'kind': kind, **named(data, {'toolCallId': 'call_id', 'agentName': 'name'})})
    elif kind == 'session.error':
        events.append({'kind': kind, **named(data, {'errorType': 'error_type', 'message': 'message'})})
    elif kind == 'abort':
        events.append({'kind': kind, **named(data, {'reason': 'reason'})})
    elif isinstance(kind, str) and kind.startswith('session.compaction'):
        warnings.add('Compaction occurred; do not assume complete history from a summary.')
    elif kind not in COPILOT_MODELS:
        warnings.add(f'Unsupported copilot record: {kind}')
    return [{**event, **sidechain} for event in events]


def extract(path, format):
    data = path.read_bytes()
    events, skipped, warnings, seen, models = [], collections.Counter(), set(), set(), set()
    meta, meter = {}, Meter(format)
    for line, text in enumerate(data.decode().splitlines(), 1):
        if not text.strip():
            continue
        try:
            row = json.loads(text)
            if not isinstance(row, dict):
                raise ValueError('record is not an object')
        except (ValueError, TypeError) as error:
            raise ValueError(f'{path}:{line}: invalid JSON record') from error
        kind = row.get('type')
        if format == 'claude':
            model = row.get('message', {}).get('model') if kind == 'assistant' and isinstance(row.get('message'), dict) else None
            if isinstance(model, str) and model and model != CLAUDE_NO_MODEL:
                models.add(model)
            if not meta and isinstance(row.get('sessionId'), str):
                meta.update({'kind': 'session_meta', 'id': row['sessionId'], 'evidence': f'{path.resolve()}:{line}'})
                events.append(meta)
            if meta:
                # Records carry metadata unevenly; keep the first value of each field.
                fields = {'cwd': row.get('cwd'), 'cli_version': row.get('version'),
                          'git_branch': row.get('gitBranch'), 'agent_id': row.get('agentId'), 'model': model}
                for name, value in fields.items():
                    if isinstance(value, str) and value and name not in meta:
                        meta[name] = value
        if format in {'claude', 'copilot'}:
            try:
                produced = claude_events(row, warnings) if format == 'claude' else copilot_events(row, warnings, models)
            except ValueError as error:
                raise ValueError(f'{path}:{line}: {error}') from error
            meter.read(row, produced)
            if not produced:
                skipped[str(kind)] += 1
            for event in produced:
                identity = event.get('id') if event['kind'] == 'tool_use' else \
                    event.get('call_id') or row.get('uuid' if format == 'claude' else 'id')
                key = (event['kind'], identity, json.dumps(event, sort_keys=True))
                if identity and key in seen:
                    skipped['duplicate'] += 1
                    continue
                seen.add(key)
                event['evidence'] = f'{path.resolve()}:{line}'
                if row.get('timestamp'):
                    event['timestamp'] = row['timestamp']
                events.append(event)
            continue
        payload = row.get('payload', {}) if format == 'rollout' else row
        if not isinstance(payload, dict):
            raise ValueError(f'{path}:{line}: payload is not an object')
        event = None
        if format == 'rollout':
            if kind in {'session_meta', 'turn_context'}:
                keys = ['id', 'session_id', 'cwd', 'cli_version', 'model', 'effort', 'turn_id', 'git']
                event = {'kind': kind, **{k: payload[k] for k in keys if k in payload}}
                if isinstance(payload.get('model'), str) and payload['model']:
                    models.add(payload['model'])
            elif kind == 'response_item':
                item = payload.get('type')
                if item == 'message' and payload.get('role') in {'user', 'assistant'}:
                    phase = payload.get('phase', payload.get('channel'))
                    if payload['role'] == 'assistant' and phase not in {'commentary', 'final_answer', 'final'}:
                        warnings.add('Assistant messages without a known public phase were omitted.')
                    else:
                        content = payload.get('content', [])
                        parts = [c['text'] for c in content if c.get('type') in {'input_text', 'output_text'} and isinstance(c.get('text'), str)]
                        if len(parts) != len(content):
                            warnings.add('Non-text message content was omitted; inspect original attachments if needed.')
                        event = {'kind': 'message', 'role': payload['role'], 'phase': phase, 'text': '\n'.join(parts)}
                elif item in {'function_call', 'custom_tool_call', 'function_call_output', 'custom_tool_call_output'}:
                    keys = ['call_id', 'name', 'arguments', 'input', 'output', 'status']
                    event = {'kind': item, **{k: payload[k] for k in keys if k in payload}}
                elif item not in {'message', 'reasoning'}:
                    warnings.add(f'Unsupported response item: {item}')
            elif kind == 'compacted':
                warnings.add('Compaction occurred; do not assume complete history from a summary.')
            elif kind not in {'event_msg', 'world_state', 'token_usage_record'}:
                warnings.add(f'Unsupported rollout record: {kind}')
        else:
            if kind in {'thread.started', 'turn.started', 'turn.completed', 'turn.failed', 'error'}:
                keys = ['thread_id', 'usage', 'error', 'message']
                event = {'kind': kind, **{k: row[k] for k in keys if k in row}}
            elif kind in {'item.started', 'item.updated', 'item.completed'}:
                item = row.get('item', {})
                if not isinstance(item, dict):
                    raise ValueError(f'{path}:{line}: item is not an object')
                item_kind = item.get('type')
                # Explicitly allow public fields; never copy a reasoning item.
                fields = {
                    'agent_message': ['text'],
                    'command_execution': ['command', 'aggregated_output', 'exit_code', 'status'],
                    'file_change': ['changes', 'status'],
                    'mcp_tool_call': ['server', 'tool', 'arguments', 'result', 'error', 'status'],
                    'web_search': ['query', 'action'],
                    'todo_list': ['items'],
                    'error': ['message'],  # a notice that did not end the turn
                }
                if item_kind in fields:
                    event = {'kind': kind, 'item_type': item_kind,
                             **{k: item[k] for k in ['id'] + fields[item_kind] if k in item}}
                elif item_kind != 'reasoning':
                    warnings.add(f'Unsupported exec item: {item_kind}')
            else:
                warnings.add(f'Unsupported exec record: {kind}')
        meter.read(row, [event] if event else [])
        if event is None:
            skipped[str(kind)] += 1
            continue
        identity = (payload.get('call_id') or payload.get('id')) if format == 'rollout' else event.get('id')
        # Duplicate identical records can occur; keep genuine updates with changed data.
        key = (event['kind'], identity, json.dumps(event, sort_keys=True))
        if identity and key in seen:
            skipped['duplicate'] += 1
            continue
        seen.add(key)
        event['evidence'] = f'{path.resolve()}:{line}'
        if row.get('timestamp'):
            event['timestamp'] = row['timestamp']
        if format == 'rollout':
            turn = payload.get('internal_chat_message_metadata_passthrough', {}).get('turn_id')
            if turn:
                event['turn_id'] = turn
        events.append(event)
    if not events:
        raise ValueError(f'{path}: no supported public events for {format}')
    source = {'path': str(path.resolve()), 'format': format, 'sha256': hashlib.sha256(data).hexdigest(),
              'models': sorted(models), 'events': events, 'skipped_records': dict(skipped), 'warnings': sorted(warnings),
              **meter.results()}
    if format == 'claude':
        # Claude Code keeps subagent transcripts beside the parent as <session>/subagents/*.jsonl.
        children = sorted(str(p.resolve()) for p in (path.parent / path.stem / 'subagents').glob('*.jsonl'))
        if children:
            source['child_sessions'] = children
    return source


def read_history(path):
    """Read one task's retained state; unavailable evidence remains an explicit gap."""
    path = path.expanduser().resolve()
    records, states, gaps, sessions = [], [], [], {}
    task_id = project = None
    for line, text in enumerate(path.read_text().splitlines(), 1):
        record = json.loads(text)
        if not isinstance(record, dict) or record.get('schema_version') != 1:
            raise ValueError(f'{path}:{line}: unsupported history schema')
        if task_id is None:
            task_id, project = record['task_id'], record['project']
            if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,63}', task_id) or not Path(project).is_absolute():
                raise ValueError('History needs a valid task id and absolute project')
        if record['task_id'] != task_id or record['project'] != project:
            raise ValueError('History mixes tasks or projects')
        link, snapshot = record['session'], record['snapshot']
        if not isinstance(link, dict) or not isinstance(snapshot, dict):
            raise ValueError('History session and snapshot must be objects')
        if link['format'] not in FORMATS or not link['id'] or not Path(link['path']).is_absolute():
            raise ValueError('Invalid history session link')
        start, end = link.get('from_line'), link['captured_through_line']
        if type(end) is not int or end < 1 or (start is not None and (type(start) is not int or not 1 <= start <= end)):
            raise ValueError('Invalid history session bounds')
        key = str(Path(link['path']).resolve())
        if key in sessions and (sessions[key]['id'], sessions[key]['format']) != (link['id'], link['format']):
            raise ValueError('Conflicting identities for one session path')
        sessions[key] = link
        relative = Path(snapshot['path'])
        digest = snapshot['sha256']
        if not re.fullmatch(r'[a-f0-9]{64}', digest) or relative != Path('todo') / (digest + '.md'):
            raise ValueError('Invalid snapshot reference')
        retained = (path.parent / relative).resolve()
        if not retained.is_relative_to(path.parent):
            raise ValueError('Snapshot escapes task history')
        if retained.exists():
            data = retained.read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError(f'{retained}: snapshot hash mismatch')
            states.append({'path': str(retained), 'sha256': digest, 'text': data.decode(),
                           'captured_at': record['recorded_at'], 'reason': record['reason'],
                           'session_id': link['id'], 'evidence': f'{path}:{line}',
                           'scope': 'Retained TODO at this checkpoint; not every intermediate edit.'})
        else:
            gaps.append(f'Missing retained TODO: {retained}')
        records.append(record)
    if not records:
        raise ValueError('Task history is empty')
    return {'path': str(path), 'task_id': task_id, 'project': project, 'records': records,
            'todo_snapshots': states, 'sessions': list(sessions.values()), 'gaps': gaps}


def rubric_markers(case, suite_path=None):
    """Strings an agent could only know by reading the rubric: the suite file, the case id and its criterion ids."""
    names = [case['id'].split('::')[0], *(criterion(c)['id'] for c in case['outcome_criteria'])]
    markers = {name for name in names if len(name) >= 8 and re.search(r'[-_]', name)}
    if suite_path:
        markers |= {str(suite_path.resolve()), suite_path.name}
    return sorted(markers)


def exposure(sources, markers, limit=40):
    """Where rubric markers appear in the session. A hit is a lead for the judge, not a verdict."""
    hits = []
    for source in sources:
        for event in source['events']:
            if event.get('kind') == 'message' and event.get('role') == 'user':
                continue  # The requester may name a criterion; only the agent's side can show it read the rubric.
            text = json.dumps({k: v for k, v in event.items() if k != 'evidence'})
            hits += [{'marker': marker, 'kind': event['kind'], 'evidence': event.get('evidence')}
                     for marker in markers if marker in text]
    return hits[:limit], len(hits)


def measured(sources):
    """Tokens and agent working time summed over the sources, each left None unless every source that should carry it does."""
    notes, counted, reviewed = [], {}, {source['path'] for source in sources}
    for source in sources:
        usage = source.get('usage')
        if not usage:
            notes.append(f"No token usage in {source['path']}")
            continue
        # A running total already holds the thread's earlier turns: count each thread once, at its largest.
        key = ('thread', usage['thread']) if usage.get('running_total') and usage.get('thread') else ('path', source['path'])
        if key not in counted or usage['total_tokens'] > counted[key]['total_tokens']:
            counted[key] = usage
        if usage.get('running_total'):
            notes.append(f"Tokens in {source['path']} are a running total for its thread: earlier turns and runs are in it")
        reported = (source.get('reported') or {}).get('total_tokens')
        if reported is not None and reported != usage['total_tokens']:
            notes.append(f"The host reports {reported} tokens for {source['path']}; its records sum to {usage['total_tokens']}")
    unread = sorted({child for source in sources for child in source.get('child_sessions', [])} - reviewed)
    if unread:
        notes.append(f'Tokens are left out: {len(unread)} child session(s) are not extracted')
    detail = {field: sum(usage[field] for usage in counted.values()) for field in (*TOKENS, 'total_tokens')} if counted else None
    whole_task = bool(sources) and all(source.get('usage') for source in sources) and not unread
    timed = [source for source in sources if not source.get('child')]
    notes += [f"No usable timestamps in {source['path']}" for source in timed if not source.get('timing')]
    working = round(sum(source['timing']['working_seconds'] for source in timed) / 60, 3) \
        if timed and all(source.get('timing') for source in timed) else None
    return {'tokens': detail['total_tokens'] if whole_task else None, 'working_minutes': working, 'detail': detail,
            'reported': [{'source': source['path'], **source['reported']} for source in sources if source.get('reported')],
            'notes': notes, 'definitions': DEFINITIONS}


def prepare(paths, format, case, label, todos=(), history=None, suite_path=None):
    if len({p.resolve() for p in paths}) != len(paths):
        raise ValueError('Duplicate session path')
    sources = [extract(path, format) for path in paths]
    gaps = list(history['gaps']) if history else []
    if history:
        for link in history['sessions']:
            path = Path(link['path'])
            source = next((s for s in sources if s['path'] == str(path.resolve())), None)
            if not path.exists():
                gaps.append(f"Missing linked session {link['id']}: {path}")
                continue
            if source is None:
                source = extract(path, link['format'])
                sources.append(source)
            ids = [e.get('id') or e.get('session_id') for e in source['events'] if e['kind'] == 'session_meta']
            ids += [e.get('thread_id') for e in source['events'] if e['kind'] == 'thread.started']
            if source['format'] != link['format'] or link['id'] not in ids:
                raise ValueError(f'{path}: linked session identity/format mismatch')
            count = len(path.read_text().splitlines())
            if any(r['session']['captured_through_line'] > count for r in history['records'] if r['session']['path'] == link['path']):
                gaps.append(f'Linked session is shorter than its recorded checkpoint: {path}')
    reviewed = {s['path'] for s in sources}
    for source in sources:
        for child in source.get('child_sessions', []):
            if child not in reviewed:
                gaps.append(f"Child session not extracted (add it with --session): {child}")
    captured = datetime.datetime.now(datetime.timezone.utc).isoformat()
    states = list(history['todo_snapshots']) if history else []
    for path in todos:
        data = path.read_bytes()
        states.append({'path': str(path.resolve()), 'captured_at': captured,
                       'sha256': hashlib.sha256(data).hexdigest(), 'text': data.decode(),
                       'scope': 'Current file at extraction time; not historical session state.'})
    packet = {'schema_version': 1, 'case_id': case['id'], 'captured_at': captured,
              'suite_sha256': hashlib.sha256(suite_path.read_bytes()).hexdigest() if suite_path and suite_path.is_file() else None,
              'models': sorted({model for source in sources for model in source['models']}),
              'usage': measured(sources), 'sources': sources, 'todo_snapshots': states,
              'limitations': ['Public records only; no reasoning/thinking, system, developer or injected context messages.',
                              'No inferred skill invocations, parent relationships, action steps or success.',
                              'Source line numbers are evidence references, not useful-action steps.',
                              'Coverage and task boundaries require review, including any child sessions.',
                              'No historical code or environment snapshot is created.']}
    if history:
        packet['task_history'] = {k: history[k] for k in ['path', 'task_id', 'project', 'records']}
        packet['limitations'].append('A session can contain several tasks; checkpoint bounds are hints, not proof of task membership or completion.')
    hits, total = exposure(sources, rubric_markers(case, suite_path))
    packet['rubric_exposure'] = {'markers_found': total, 'hits': hits,
                                 'scope': 'Rubric file names and ids found outside user messages. Judge each: a suite '
                                          'written after the session cannot have been read during it.'}
    if total:
        gaps.append(f'{total} rubric marker(s) appear in the session: review rubric_exposure before judging outcomes')
    packet['gaps'] = gaps
    # `models` and `cost` repeat what the records carry, absent where they carry none; neither is a judgement.
    cost = {field: packet['usage'][key] for field, key in [('tokens', 'tokens'), ('wall_minutes', 'working_minutes')]
            if packet['usage'][key] is not None}
    observation = {'case_id': case['id'], 'label': label, 'models': packet['models'] or None, 'rubric_exposed': None,
                   'provenance': 'session-review:' + ','.join(s['path'] for s in sources),
                   'complete': False,
                   'coverage': {k: False for k in ['invocations', 'actions', 'questions', 'decisions']},
                   'invocations': [], 'actions': [], 'questions': [], 'decisions': [], 'cost': cost,
                   # The earliest record of the task's own sessions: when the work began, which a registered proposal must precede.
                   **({'started_at': min(firsts)} if (firsts := [s['timing']['first_record_at'] for s in sources
                                                                if not s.get('child') and s.get('timing')]) else {}),
                   'outcome': {criterion(c)['id']: {'passed': None, 'evidence': []} for c in case['outcome_criteria']}}
    return packet, observation


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--session', type=Path, action='append', default=[], help='Repeat for task continuations/child sessions, in review order')
    parser.add_argument('--format', choices=sorted(FORMATS), help='Required for explicit --session paths')
    parser.add_argument('--history', type=Path, help="One task's history.jsonl; loads its TODO versions and linked sessions")
    parser.add_argument('--profile', help="Bundle or project specifics: a path, a sibling skill's name, or 'none'")
    parser.add_argument('--suite', type=Path, help="Defaults to the profile's suite")
    parser.add_argument('--case-id', required=True)
    parser.add_argument('--label', required=True)
    parser.add_argument('--todo', type=Path, action='append', default=[])
    parser.add_argument('--project', type=Path, help='Target project identity; defaults to history project or working directory')
    parser.add_argument('--store', type=Path, help="Artifact store; defaults to the profile's, else ~/.agent/agent-eval")
    parser.add_argument('--output', type=Path, help='Explicit new review directory, overriding the store layout; never overwritten')
    args = parser.parse_args()
    try:
        profile = load_profile(args.profile, args.project)
        suite_path = args.suite or profile.get('suite')
        if suite_path is None:
            raise ValueError('Supply --suite, or a profile that names one')
        cases = [c for c in expand(load(suite_path)) if c['id'] == args.case_id]
        if len(cases) != 1:
            raise ValueError('Case id must identify exactly one scenario in the supplied suite')
        if not args.history and not args.session:
            raise ValueError('Supply --history or --session')
        if args.session and not args.format:
            raise ValueError('Explicit sessions require --format')
        history = read_history(args.history) if args.history else None
        project = project_identity(args.project or (Path(history['project']) if history else Path.cwd()))
        if history and project != project_identity(Path(history['project'])):
            raise ValueError('Project does not match task history')
        packet, observation = prepare(args.session, args.format, cases[0], args.label, args.todo, history, suite_path)
        task_id = history['task_id'] if history else args.case_id
        output = args.output.expanduser() if args.output else review_directory(project, task_id, args.label, args.store or profile.get('store'))
        packet['project'] = str(project)
        packet['profile'] = profile.get('name')
        output.mkdir(parents=True, exist_ok=False)
        for name, value in [('evidence.json', packet), ('observation.json', observation)]:
            (output / name).write_text(json.dumps(value, indent=2) + '\n')
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.exit(2, f'{error}\n')
    print(f'{output}: evidence extracted; observation is unjudged, coverage remains false')


if __name__ == '__main__':
    main()
