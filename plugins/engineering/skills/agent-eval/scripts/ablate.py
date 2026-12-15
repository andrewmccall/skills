#!/usr/bin/env python3
"""Put one rule of a skill on trial: write the skill without it, so a paired retest can ask whether it earns its place.

A rule is one section, paragraph, list item or line of a skill's instructions. For each selector given, this writes,
in the private store, a copy of the skill without that rule, the exact diff, the removed text with its approximate
token cost, and a draft proposal whose decision rule (`roles: rule`) keeps the rule only if the skill with it beats
the skill without it beyond the noise floor, and otherwise deletes it. Several selectors make several arms, each
removing one rule: they are never merged.

Selectors, each matching exactly one place in the file or refused:
  --heading TEXT    a Markdown heading and its section, up to the next heading of the same or a higher level.
                    TEXT is the heading line with its hashes (`## Verify`), or its text alone at any level.
  --item TEXT       the list item holding TEXT, with its wrapped lines and nested items.
  --paragraph TEXT  the block of consecutive non-blank lines holding TEXT.
  --line TEXT       the one line holding TEXT.
  --lines A-B       lines A to B of the file, 1-based and inclusive.
TEXT is an exact substring that must occur once in the file; zero or several occurrences are refused.

Nothing here edits the real skill, registers a proposal or runs an agent. See references/ablation.md.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import sys
import uuid
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))  # the sibling scripts, also under `python3 -I`
import evaluate  # noqa: E402
from adapter import tree_digest  # noqa: E402  the digest the adapter records for each installed skill
from propose import copy_skill, make_diff, private_tree, skill_name  # noqa: E402
from session import project_key, store_name  # noqa: E402
from trigger import approximate_tokens, CHARS_PER_TOKEN  # noqa: E402  the screen's estimate, so the costs compare

SELECTORS = evaluate.SELECTORS
HEADING = re.compile(r'^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$')
FENCE = re.compile(r'^\s*(`{3,}|~{3,})')
MARKER = re.compile(r'^(\s*)([-*+]|\d{1,9}[.)])(?:\s|$)')
THEMATIC = re.compile(r'^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$')


def now():
    return datetime.datetime.now(datetime.timezone.utc)


# --------------------------------------------------------------------------------------------- reading the file

class Document:
    """A text file as lines, with the front matter and fenced code marked so that neither is read as structure."""

    def __init__(self, text):
        self.text = text
        self.lines = text.splitlines(keepends=True)
        self.starts, offset = [], 0
        for line in self.lines:
            self.starts.append(offset)
            offset += len(line)
        self.front = 0  # lines of front matter, the closing marker included
        if self.lines and self.lines[0].rstrip('\r\n') == '---':
            for index in range(1, len(self.lines)):
                if self.lines[index].rstrip('\r\n') in {'---', '...'}:
                    self.front = index + 1
                    break
        self.fenced, opened = [False] * len(self.lines), None
        for index in range(self.front, len(self.lines)):
            found = FENCE.match(self.lines[index])
            if opened is None and found:
                opened = found.group(1)
                self.fenced[index] = True
            elif opened is not None:
                self.fenced[index] = True
                if found and found.group(1)[0] == opened[0] and len(found.group(1)) >= len(opened) \
                        and not self.lines[index].strip()[len(found.group(1)):].strip():
                    opened = None

    def line(self, index):
        return self.lines[index].rstrip('\r\n')

    def blank(self, index):
        return not self.line(index).strip()

    def line_at(self, offset):
        """The 0-based line holding a character offset."""
        low, high = 0, len(self.starts) - 1
        while low < high:
            middle = (low + high + 1) // 2
            if self.starts[middle] <= offset:
                low = middle
            else:
                high = middle - 1
        return low

    def heading(self, index):
        """(level, text) for a Markdown heading outside fences and front matter, else None."""
        if index < self.front or self.fenced[index]:
            return None
        found = HEADING.match(self.line(index))
        return (len(found.group(1)), (found.group(2) or '').strip()) if found else None

    def marker(self, index):
        """The indentation of a list item's marker line, else None."""
        if index < self.front or self.fenced[index] or THEMATIC.match(self.line(index)):
            return None
        found = MARKER.match(self.line(index).expandtabs(4))
        return len(found.group(1)) if found else None


def indent(text):
    expanded = text.expandtabs(4)
    return len(expanded) - len(expanded.lstrip(' '))


def match(document, text, kind):
    """The (first, last) lines an exact substring spans. Refused unless it occurs exactly once."""
    if not text:
        raise ValueError(f'--{kind} needs the text to find')
    found, start = [], document.text.find(text)
    while start != -1:
        found.append(start)
        start = document.text.find(text, start + 1)
    if len(found) != 1:
        where = '' if not found else ': lines ' + ', '.join(str(document.line_at(at) + 1) for at in found[:10])
        raise ValueError(f'--{kind} {text!r} occurs {len(found)} times in the file{where}; it must occur exactly once. '
                         'Quote more of the line, or use --lines')
    return document.line_at(found[0]), document.line_at(found[0] + len(text) - 1)


def by_heading(document, text):
    wanted = text.strip()
    level = None
    if wanted.startswith('#'):
        parsed = HEADING.match(wanted)
        if not parsed:
            raise ValueError(f'--heading {text!r} is not a Markdown heading line')
        level, wanted = len(parsed.group(1)), (parsed.group(2) or '').strip()
    headings = [(index, found) for index in range(len(document.lines)) for found in [document.heading(index)] if found]
    hits = [index for index, (found_level, found_text) in headings
            if ' '.join(found_text.split()) == ' '.join(wanted.split()) and level in (None, found_level)]
    if len(hits) != 1:
        listed = '; '.join(f"line {index + 1}: {'#' * lvl} {txt}" for index, (lvl, txt) in headings[:20])
        raise ValueError(f'--heading {text!r} matches {len(hits)} headings'
                         + (': lines ' + ', '.join(str(index + 1) for index in hits) if hits else '')
                         + f'; it must match exactly one. Headings in the file: {listed or "none"}')
    first = hits[0]
    own = document.heading(first)[0]
    last = len(document.lines) - 1
    for index, (found_level, _) in headings:
        if index > first and found_level <= own:
            last = index - 1
            break
    return first, last


def item_end(document, first, column):
    """The last line of the list item whose marker, at `column`, is on line `first`."""
    end, index = first, first + 1
    while index < len(document.lines):
        if document.blank(index):
            following = next((n for n in range(index + 1, len(document.lines)) if not document.blank(n)), None)
            if following is None or indent(document.line(following)) <= column:
                break
        elif indent(document.line(index)) > column:
            end = index
        elif document.blank(index - 1) or document.marker(index) is not None or document.heading(index) \
                or document.fenced[index] or document.line(index).lstrip().startswith('>') or THEMATIC.match(document.line(index)):
            break
        else:
            end = index  # a lazy continuation line of the item's paragraph
        index += 1
    return end


def by_item(document, text):
    first, last = match(document, text, 'item')
    found = None
    for index in range(first, document.front - 1, -1):
        column = document.marker(index)
        if column is not None:
            end = item_end(document, index, column)
            if end >= first:
                found = (index, end)  # the nearest marker above whose item reaches the match: the innermost item
                break
    if found is None:
        raise ValueError(f'--item {text!r} is on line {first + 1}, which is in no list item: use --line or --paragraph')
    if last > found[1]:
        raise ValueError(f'--item {text!r} runs past the item on lines {found[0] + 1}-{found[1] + 1}')
    return found


def by_paragraph(document, text):
    first, last = match(document, text, 'paragraph')
    if document.blank(first) or document.heading(first):
        raise ValueError(f'--paragraph {text!r} is on a {"blank line" if document.blank(first) else "heading"}: '
                         'use --heading for a section')

    def stops(index):
        fence = document.fenced[index] and FENCE.match(document.lines[index])
        return document.blank(index) or bool(document.heading(index)) or bool(fence) or index < document.front

    start = first
    while start > 0 and not stops(start - 1):
        start -= 1
    end = first
    while end + 1 < len(document.lines) and not stops(end + 1):
        end += 1
    if last > end:
        raise ValueError(f'--paragraph {text!r} runs past the paragraph on lines {start + 1}-{end + 1}')
    return start, end


def by_line(document, text):
    first, last = match(document, text, 'line')
    if last != first:
        raise ValueError(f'--line {text!r} spans lines {first + 1}-{last + 1}: use --lines')
    return first, first


def by_lines(document, value):
    span = parse_span(value) if isinstance(value, str) else value
    evaluate.line_span(span, '--lines')
    if span[1] > len(document.lines):
        raise ValueError(f'--lines {span[0]}-{span[1]} runs past the end of the file, at line {len(document.lines)}')
    return span[0] - 1, span[1] - 1


def parse_span(value):
    found = re.fullmatch(r'\s*(\d+)\s*(?:-\s*(\d+)\s*)?', value)
    if not found:
        raise ValueError(f'--lines takes A-B or A, line numbers from 1: {value!r}')
    first = int(found.group(1))
    return [first, int(found.group(2) or first)]


RESOLVE = {'heading': by_heading, 'item': by_item, 'paragraph': by_paragraph, 'line': by_line, 'lines': by_lines}


def select(text, kind, value):
    """Resolve one selector: the removal, as {first, last (0-based, inclusive), removed text, text left}."""
    if kind not in RESOLVE:
        raise ValueError('A selector is one of ' + ', '.join(SELECTORS))
    document = Document(text)
    if not document.lines:
        raise ValueError('The file is empty: there is no rule to remove')
    first, last = RESOLVE[kind](document, value)
    if first < document.front:
        raise ValueError(f'Lines {first + 1}-{last + 1} reach the front matter, which is the skill\'s metadata, not a rule. '
                         'To test the description, use trigger.py probe')
    removed = ''.join(document.lines[first:last + 1])
    if not removed.strip():
        raise ValueError(f'Lines {first + 1}-{last + 1} are blank: there is no rule there')
    # Removing a block between two blank lines would leave two: drop the one after it, so the file keeps its shape.
    tidy = last + 1 < len(document.lines) and document.blank(last + 1) and (first == document.front or document.blank(first - 1))
    kept = document.lines[:first] + document.lines[last + 1 + tidy:]
    return {'first': first, 'last': last, 'removed': removed, 'text': ''.join(kept)}


# ------------------------------------------------------------------------------------------------------ writing

def refuse_public(target):
    """Refuse a store inside a Git working tree with a remote, as `evaluate.py validate` refuses held-out cases."""
    target = Path(target).expanduser().resolve()
    existing = next(path for path in [target, *target.parents] if path.exists())
    exposure = evaluate.repository_exposure(existing / '.ablation')
    if exposure:
        top, urls = exposure
        raise ValueError(f'Refusing to write at {target}: it is inside the Git repository {top} with remote '
                         f'{", ".join(urls)}, which may be public. Keep ablations in the private store')


def private_write(path, text):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'w', newline='') as stream:
        stream.write(text)


def target_file(skill, relative):
    """The file inside the skill that holds the rules, as UTF-8 text. Refuses a path that leaves the skill or a link."""
    parts = Path(relative).parts
    if not relative or Path(relative).is_absolute() or '..' in parts:
        raise ValueError(f'--file is a path inside the skill directory: {relative!r}')
    path = skill / relative
    if path.is_symlink() or any((skill / Path(*parts[:n])).is_symlink() for n in range(1, len(parts))):
        raise ValueError(f'--file {relative} is or goes through a link; name the file itself')
    if not path.is_file():
        raise ValueError(f'--file {relative} is not a file in {skill}')
    try:
        return path.read_bytes().decode('utf-8')
    except UnicodeDecodeError:
        raise ValueError(f'--file {relative} is not UTF-8 text') from None


def surface(relative):
    return 'body' if relative == 'SKILL.md' else relative


def draft(name, relative, kind, value, entry, held_out):
    """A draft proposal: unregistered, the owner's to edit. The rule stays only if it beats the skill without it."""
    shown = f'lines {value[0]}-{value[1]}' if kind == 'lines' else f'the {kind} {value!r}'
    ablation = {'file': relative, 'selector': {kind: value}, 'sha256': entry['sha256'],
                'lines': entry['lines'], 'chars': entry['chars'], 'tokens': entry['tokens'],
                'with_sha256': entry['with_sha256'], 'without_sha256': entry['without_sha256']}
    return {'schema_version': 1, 'decision': 'change',
            'reason': f"Rule on trial: {shown} in {relative} of {name} (lines {entry['lines'][0]}-{entry['lines'][1]}, "
                      f"~{entry['tokens']} tokens). It stays only if the skill with it beats the skill without it beyond "
                      'the noise floor, on outcome, then wall time, then tokens; otherwise it is deleted. Say here which '
                      'cases you expect it to serve.',
            'lessons': [],
            'retest': {'threshold': 'The skill with the rule clears a gate beyond the noise floor: outcome higher, or, '
                                    'with outcome level, wall time or tokens lower; and no case regresses',
                       'if_better': 'Keep the rule', 'if_same': 'Delete the rule',
                       'if_worse': 'Delete the rule and keep the cases it regressed'},
            'decision_rule': {'skill': name, 'surface': surface(relative), 'held_out': held_out, 'roles': 'rule',
                              'ablation': ablation}}


def commands(root, entries, name, scripts=SCRIPTS):
    """The owner's procedure for each arm: register, the without-rule copy twice, the with-rule skill once, compare."""
    adapter = f'python3 {scripts}/adapter.py --host <host> --fixture <fixture>'
    run = f'python3 {scripts}/evaluate.py --suite <suite> run --isolation \'<what the agent could reach>\''
    lines = ['# Review each change.diff and proposal.json (held_out, reason), then register every arm before any run:']
    lines += [f'python3 {scripts}/evaluate.py register --proposal {root}/rules/{entry["arm"]}/proposal.json' for entry in entries]
    lines.append('# The skill with every rule, once: one run serves every arm registered before it.')
    lines.append(f"{run} --label with --output {root}/runs/with.jsonl --adapter '{adapter} --artifacts {root}/runs/with "
                 f"--skill {root}/with/{name}'")
    for entry in entries:
        base = f'{root}/rules/{entry["arm"]}'
        lines.append(f'# Rule {entry["arm"]}: the skill without it, twice (the second run is the noise floor).')
        for label in ('without', 'without-again'):
            lines.append(f"{run} --label {label} --output {base}/runs/{label}.jsonl --adapter '{adapter} "
                         f"--artifacts {base}/runs/{label} --skill {base}/without/{name}'")
    lines.append('# Extract and judge every run (blind.py for the judge), score each, then per arm:')
    for entry in entries:
        base = f'{root}/rules/{entry["arm"]}'
        lines.append(f'python3 {scripts}/evaluate.py compare --baseline {base}/runs/without-score.json '
                     f'--candidate {root}/runs/with-score.json --noise-baseline {base}/runs/without-again-score.json '
                     f'--proposal {base}/proposal.json --report {base}/comparison.md --json {base}/comparison.json')
    return lines


def ablate(skill, file, selectors, store=None, *, output=None, ablation_id=None, held_out='all', dry_run=False, project=None):
    """Resolve every selector against the file; unless a dry run, write one arm per selector. Returns the manifest."""
    skill = Path(skill).expanduser().resolve()
    if not (skill / 'SKILL.md').is_file():
        raise ValueError(f'--skill takes a skill directory holding SKILL.md: {skill}')
    if not selectors:
        raise ValueError('Name at least one rule: ' + ', '.join(f'--{kind}' for kind in SELECTORS))
    if held_out != 'all' and (not isinstance(held_out, list) or not held_out or len(set(held_out)) != len(held_out)):
        raise ValueError("--held-out is 'all' or distinct case ids")
    relative = Path(file).as_posix()
    text = target_file(skill, relative)
    name = skill_name(skill)
    entries, seen = [], {}
    for number, (kind, value) in enumerate(selectors, 1):
        value = parse_span(value) if kind == 'lines' and isinstance(value, str) else value
        try:
            found = select(text, kind, value)
        except ValueError as error:
            raise ValueError(f'Rule {number}: {error}') from None
        span = (found['first'], found['last'])
        if span in seen:
            raise ValueError(f'Rules {seen[span]} and {number} select the same lines, {span[0] + 1}-{span[1] + 1}')
        seen[span] = number
        removed = found['removed']
        entries.append({'arm': str(number), 'selector': {kind: value}, 'lines': [span[0] + 1, span[1] + 1],
                        'chars': len(removed), 'tokens': approximate_tokens(len(removed)),
                        'sha256': hashlib.sha256(removed.encode('utf-8')).hexdigest(),
                        'removed': removed, 'text': found['text']})
    manifest = {'schema_version': 1, 'created_at': now().isoformat(), 'skill': {'name': name, 'path': str(skill),
                'directory': skill.name, 'file': relative},
                'token_estimate': f'characters / {CHARS_PER_TOKEN}, rounded up, as trigger.py screen counts: an '
                                  "approximation, not any host's tokenizer",
                'held_out': held_out, 'rules': []}
    if dry_run:
        manifest['rules'] = [{key: entry[key] for key in entry if key != 'text'} for entry in entries]
        return manifest
    if project is None:
        top = evaluate.repository_exposure(skill / 'SKILL.md')
        project = Path(top[0]) if top else skill
    ablation_id = ablation_id or now().strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:6]
    store = Path(store or Path.home() / evaluate.DEFAULT_STORE).expanduser().resolve()
    root = Path(output).expanduser().resolve() if output else store / project_key(Path(project)) / 'ablations' / store_name(ablation_id)
    if root.exists():
        raise ValueError(f'Refusing to overwrite {root}')
    if root == skill or root.is_relative_to(skill) or skill.is_relative_to(root):
        raise ValueError('The ablation cannot be inside the skill it copies, or contain it')
    refuse_public(root)
    root.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    root.mkdir(mode=0o700)
    try:
        # A snapshot of the skill as ablated: the candidate arm installs it, so later edits to the real skill
        # cannot move the comparison. The copies leave caches out, so the digests are of what is installed.
        with_dir = root / 'with' / skill.name
        copy_skill(skill, with_dir)
        if (with_dir / relative).read_bytes().decode('utf-8') != text:
            raise ValueError(f'{relative} changed while it was being copied; run again')
        with_sha = tree_digest(with_dir)
        for entry in entries:
            arm = root / 'rules' / entry['arm']
            without = arm / 'without' / skill.name
            copy_skill(with_dir, without)
            with (without / relative).open('w', encoding='utf-8', newline='') as stream:
                stream.write(entry.pop('text'))
            diff, problems = make_diff(with_dir, without)
            if problems:
                raise ValueError('; '.join(problems))
            entry.update({'with_sha256': with_sha, 'without_sha256': tree_digest(without),
                          'path': str(arm), 'without': str(without), 'with': str(with_dir)})
            private_write(arm / 'change.diff', diff)
            private_write(arm / 'removed.txt', entry['removed'])
            proposal = draft(name, relative, *next(iter(entry['selector'].items())), entry, held_out)
            evaluate.validate_proposal(proposal)
            private_write(arm / 'proposal.json', json.dumps(proposal, indent=2) + '\n')
            private_write(arm / 'rule.json', json.dumps({key: entry[key] for key in entry if key != 'removed'}, indent=2) + '\n')
        manifest['rules'] = [{key: entry[key] for key in entry if key != 'removed'} for entry in entries]
        manifest['path'] = str(root)
        manifest['commands'] = commands(root, entries, skill.name)
        private_write(root / 'manifest.json', json.dumps(manifest, indent=2) + '\n')
    except BaseException:
        shutil.rmtree(root, ignore_errors=True)  # nothing half-written is left in the store
        raise
    private_tree(root)
    for entry in manifest['rules']:
        entry['removed'] = next(e['removed'] for e in entries if e['arm'] == entry['arm'])
    return manifest


# ------------------------------------------------------------------------------------------------------- output

def numbered(text, first):
    return ''.join(f'  {first + offset:>5} | {line}' for offset, line in enumerate(text.splitlines(keepends=True))) \
        + ('' if text.endswith('\n') else '\n')


def summary(manifest, dry_run):
    out = [] if dry_run else [manifest['path']]
    skill = manifest['skill']
    out.append(f"{'Dry run, nothing written: ' if dry_run else ''}{len(manifest['rules'])} rule(s) of {skill['name']} "
               f"({skill['file']}), each its own arm. Tokens are {manifest['token_estimate']}.")
    for entry in manifest['rules']:
        (kind, value), = entry['selector'].items()
        shown = f'{value[0]}-{value[1]}' if kind == 'lines' else repr(value)
        out.append('')
        out.append(f"Rule {entry['arm']}: --{kind} {shown}: lines {entry['lines'][0]}-{entry['lines'][1]}, {entry['chars']} "
                   f"characters, ~{entry['tokens']} tokens, sha256 {entry['sha256'][:12]}"
                   + (f"; {entry['path']}" if 'path' in entry else ''))
        out.append('Removed:')
        out.append(numbered(entry['removed'], entry['lines'][0]).rstrip('\n'))
    if not dry_run:
        out += ['', 'Nothing was registered or run, and the real skill is unchanged. Next (references/ablation.md):', '',
                *manifest['commands']]
    return '\n'.join(out) + '\n'


class Selector(argparse.Action):
    """Keep every selector, of whatever kind, in the order given: each becomes its own arm."""

    def __call__(self, parser, namespace, values, option_string=None):
        found = list(getattr(namespace, self.dest) or [])
        found.append((option_string.lstrip('-'), values))
        setattr(namespace, self.dest, found)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--profile', help="Whose store to write in: a path, a sibling skill's name, or 'none'")
    parser.add_argument('--store', help="Private store; default the profile's, else ~/" + evaluate.DEFAULT_STORE)
    parser.add_argument('--skill', required=True, help='The skill directory, holding SKILL.md')
    parser.add_argument('--file', default='SKILL.md', help='The file inside the skill that holds the rules (default SKILL.md)')
    for kind in SELECTORS:
        parser.add_argument(f'--{kind}', dest='selectors', action=Selector, metavar='A-B' if kind == 'lines' else 'TEXT',
                            help='Repeatable; every selector is its own arm')
    parser.add_argument('--held-out', action='append', metavar='CASE',
                        help="A case id the decision rule decides on; repeatable. Default 'all'")
    parser.add_argument('--id', help='Name of the ablation directory; default a timestamp')
    parser.add_argument('--output', help='Write here instead of <store>/<project>/ablations/<id>')
    parser.add_argument('--project', help='The project whose store directory to use; default the skill\'s Git top level')
    parser.add_argument('--dry-run', action='store_true', help='Show what each selector removes; write nothing')
    args = parser.parse_args(argv)
    try:
        store = args.store
        if store is None and not args.dry_run and not args.output:
            store = evaluate.load_profile(args.profile).get('store')
        held = 'all' if not args.held_out or args.held_out == ['all'] else args.held_out
        manifest = ablate(args.skill, args.file, args.selectors or [], store, output=args.output, ablation_id=args.id,
                          held_out=held, dry_run=args.dry_run, project=Path(args.project) if args.project else None)
    except (ValueError, OSError) as error:
        parser.exit(2, f'{error}\n')
    sys.stdout.write(summary(manifest, args.dry_run))


if __name__ == '__main__':
    main()
