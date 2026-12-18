#!/usr/bin/env python3
"""Check package bytes, local links and relocation; never judge instruction meaning."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


def check(repo, originals=None):
    skill = repo / '.codex/skills/ai-agent-system-design'
    manifest = json.loads((skill / 'references/source-manifest.json').read_text())
    checked = []
    for source in manifest['sources']:
        data = (skill / 'references' / source['file']).read_bytes()
        assert hashlib.sha256(data).hexdigest() == source['sha256'], source['id']
        assert len(data) == source['bytes'], source['id']
        assert len(data.decode().splitlines()) == source['lines'], source['id']
        assert not re.search(rb'/Users/|/home/|file://|~/', data), source['id']
        if originals:
            raw = Path(originals[source['id']]).read_bytes()
            assert raw == data, source['id']
        checked.append(source['id'])
    for host in ['.codex', '.claude']:
        assert not (repo / host / 'skills/thinking-in-systems').exists(), 'obsolete active package'
    assert not (repo / 'docs/rules/agent-system-design.md').exists(), 'obsolete principles source'
    codex = skill / 'SKILL.md'
    claude = repo / '.claude/skills/ai-agent-system-design/SKILL.md'
    assert codex.read_bytes() == claude.read_bytes(), 'host skill bodies diverged'
    for host in ['.codex', '.claude']:
        p = repo / host / 'skills/ai-agent-system-design'
        for rel in ['references/framework.md', 'references/agent-system-principles.md', 'references/meadows-framework.md', 'references/systems-thinking-workflow.md', 'references/tri-model-consultation.md', 'scripts/systems_audit.py', 'tests/test_thinking_in_systems.py']:
            assert (p / rel).is_file(), (host, rel)
        for doc in [p / 'SKILL.md', *[p / 'references' / name for name in ['framework.md', 'sources-and-policy.md', 'agent-system-principles.md', 'systems-thinking-workflow.md', 'tri-model-consultation.md', 'meadows-framework.md']]]:
            text = doc.read_text()
            assert not re.search(r'/Users/|/home/|file://', text), str(doc)
            for link in re.findall(r'\]\(([^)]+)\)', text):
                if ':' not in link and not link.startswith('#'):
                    assert (doc.parent / link.split('#')[0]).exists(), (str(doc), link)
    return checked


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--originals-json', type=Path, help='optional local id-to-original-path mapping')
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[4]
    originals = json.loads(args.originals_json.read_text()) if args.originals_json else None
    checked = check(repo, originals)
    with tempfile.TemporaryDirectory(prefix='agent-design-portable-') as directory:
        relocated = Path(directory)
        # Copy only the relevant packages and sibling link targets, retaining relative symlinks.
        for host in ['.codex', '.claude']:
            for name in ['ai-agent-system-design', 'system-design', 'architecture', 'agent-memory', 'multi-model-consultation']:
                src = repo / host / 'skills' / name
                dst = relocated / host / 'skills' / name
                if name == 'ai-agent-system-design':
                    shutil.copytree(src, dst, symlinks=True)
                else:
                    dst.mkdir(parents=True)
                    shutil.copyfile(src / 'SKILL.md', dst / 'SKILL.md')
                if name == 'multi-model-consultation':
                    ref = dst / 'references/cli-consultation.md'
                    ref.parent.mkdir(exist_ok=True)
                    shutil.copyfile(src / 'references/cli-consultation.md', ref)
        check(relocated)
        for host in ['.codex', '.claude']:
            script = relocated / host / 'skills/ai-agent-system-design/scripts/systems_audit.py'
            subprocess.run([sys.executable, str(script), '--help'], check=True, capture_output=True)
    print(json.dumps({'ok': True, 'sources': checked, 'original_bytes_compared': bool(originals),
                      'relocated_hosts': ['codex', 'claude'], 'evidence': 'structural only'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
