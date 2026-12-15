#!/usr/bin/env python3
"""Validate canonical and generated engineering skills and package equality."""
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]


def tree(path):
    return {p.relative_to(path).as_posix():p.read_bytes() for p in path.rglob('*')
            if p.is_file() and '__pycache__' not in p.parts and p.suffix != '.pyc'}


PRINCIPLE=re.compile(r'`\.\./(principle-[a-z0-9-]+)/SKILL\.md`')


def principle_index(skill):
    """Return the principles auto-drew indexes: each linked exactly once, all under ## Principles."""
    text=skill.read_text()
    section=re.search(r'^## Principles\n(.*?)(?=^## )',text,re.S|re.M)
    if not section:
        raise ValueError(f'{skill.relative_to(ROOT)} has no ## Principles index')
    everywhere=PRINCIPLE.findall(text)
    indexed=PRINCIPLE.findall(section.group(1))
    repeated=sorted({name for name in everywhere if everywhere.count(name)>1})
    if repeated or len(everywhere)!=len(indexed):
        raise ValueError(f'{skill.relative_to(ROOT)}: link each principle once, in ## Principles '
                         f'(repeated: {", ".join(repeated) or "none"})')
    return set(indexed)


def indexed_matches_lock(source):
    """The principles auto-drew indexes are the ones the upstream lock pins. `setup.py update` refuses an
    upstream principle the index does not route, so the lock holds every principle at its locked commit."""
    indexed=principle_index(source/'auto-drew/SKILL.md')
    lock=json.loads((source/'auto-drew-setup/upstreams.lock.json').read_text())
    if lock.get('blocked'):
        raise ValueError(f'upstreams.lock.json is blocked until auto-drew routes change: {json.dumps(lock["blocked"])}. '
                         'Change the routes, then rerun setup.sh update --accept')
    locked={name for entry in lock['sources'].values() for name in entry['skills'] if name.startswith('principle-')}
    if indexed!=locked:
        raise ValueError('auto-drew ## Principles differs from the locked principles: '
                         f'not indexed {sorted(locked-indexed)}, not locked {sorted(indexed-locked)}')


def validate():
    import yaml  # only the full validation needs PyYAML; the index check runs without it
    source=ROOT/'skills/engineering'
    package=ROOT/'plugins/engineering'
    metadata=subprocess.run([sys.executable,str(ROOT/'scripts/host-metadata.py'),'--check',str(source)],capture_output=True,text=True)
    if metadata.returncode:
        raise ValueError('Host metadata is stale; run scripts/package-engineering-plugin.sh\n'+metadata.stdout)
    scanned=[path for base in (source,ROOT/'evals',ROOT/'docs') for path in base.rglob('*')]
    for path in scanned:
        if path.is_file() and '__pycache__' not in path.parts and path.suffix in {'.md','.json','.jsonl','.yaml','.py','.sh','.txt'}:
            found=re.search(r'\b(survival|ashes|footsteps)\b',path.read_text(),re.I)
            if found:
                raise ValueError(f'{path.relative_to(ROOT)} names a private project ({found.group(0)}); use a neutral example')
    words={source/'auto-drew/SKILL.md':1800,source/'auto-drew/references/worker.md':200}
    for path,limit in words.items():
        if len(path.read_text().split())>limit:
            raise ValueError(f'{path.relative_to(ROOT)} exceeds {limit} words')
    indexed_matches_lock(source)
    if tree(source)!=tree(package/'skills'):
        raise ValueError('Generated engineering skills differ; regenerate the package')
    for base in [source,package/'skills']:
        for skill in base.iterdir():
            if not skill.is_dir(): continue
            text=(skill/'SKILL.md').read_text()
            match=re.match(r'^---\n(.*?)\n---\n',text,re.S)
            if not match:raise ValueError(f'Invalid frontmatter: {skill}')
            metadata=yaml.safe_load(match.group(1))
            if metadata.get('name')!=skill.name or not metadata.get('description') or len(metadata['description'])>1024:
                raise ValueError(f'Invalid metadata: {skill}')
            for target in re.findall(r'\]\(([^)]+)\)',text):
                if '://' not in target and not (skill/target).exists():
                    raise ValueError(f'Missing reference: {skill}/{target}')
            agent=yaml.safe_load((skill/'agents/openai.yaml').read_text())
            if not 25<=len(agent['interface']['short_description'])<=64:
                raise ValueError(f'Invalid UI description: {skill}')
    manifest=json.loads((package/'plugin.json').read_text())
    compat=json.loads((package/'.codex-plugin/plugin.json').read_text())
    if manifest!=compat or manifest['skills']!='./skills/' or manifest['name']!='engineering':
        raise ValueError('Invalid engineering plugin manifests')
    catalog=json.loads((ROOT/'.agents/plugins/marketplace.json').read_text())
    matches=[p for p in catalog['plugins'] if p['name']=='engineering']
    if len(matches)!=1 or matches[0]['source']['path']!='./plugins/engineering':
        raise ValueError('Engineering marketplace entry missing or ambiguous')
    claude=json.loads((package/'.claude-plugin/plugin.json').read_text())
    if claude!={k:manifest[k] for k in claude} or claude['name']!='engineering':
        raise ValueError('Claude engineering plugin manifest differs from plugin.json')
    catalog=json.loads((ROOT/'.claude-plugin/marketplace.json').read_text())
    matches=[p for p in catalog['plugins'] if p['name']=='engineering']
    if len(matches)!=1 or matches[0]['source']!='./plugins/engineering':
        raise ValueError('Claude engineering marketplace entry missing or ambiguous')
    count=sum(p.is_dir() and (p/'SKILL.md').is_file() for p in source.iterdir())
    print(f'Validated {count} authored skills, generated package and manifests')

if __name__=='__main__':
    try:validate()
    except (ValueError,KeyError,OSError) as error:sys.exit(str(error))
