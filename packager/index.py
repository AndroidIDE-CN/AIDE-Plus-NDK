"""Regenerate index.json from this repository's published Release assets."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from .upstream import ROOT

REPOSITORY = 'AndroidIDE-CN/AIDE-Plus-NDK'


def gh_json(*args):
    return json.loads(subprocess.check_output(['gh', *args], text=True))


def version_key(value):
    match = re.fullmatch(r'(\d+(?:\.\d+){2})(?:-(beta|rc)(\d+))?', value)
    if not match:
        raise ValueError(f'invalid NDK version: {value}')
    numbers = tuple(int(part) for part in match[1].split('.'))
    kind = {'beta': 0, 'rc': 1, None: 2}[match[2]]
    return (*numbers, kind, int(match[3] or 0))


def release_tags(repository=REPOSITORY):
    rows = gh_json('release', 'list', '--repo', repository, '--limit', '1000',
                   '--json', 'tagName,isPrerelease')
    return [row for row in rows if re.fullmatch(r'r\d+[a-z]?(?:-(?:beta|rc)\d+)?', row['tagName'])]


def load_metadata(tag, folder, repository=REPOSITORY):
    subprocess.run(['gh', 'release', 'download', tag, '--repo', repository,
                    '--pattern', '*.tar.xz.json', '--dir', str(folder)], check=True)
    files = list(Path(folder).glob('*.tar.xz.json'))
    if len(files) != 1:
        raise ValueError(f'{tag}: expected one NDK sidecar, found {len(files)}')
    meta = json.loads(files[0].read_bytes())
    if meta.get('tag') != tag or meta.get('kind') != 'ndk':
        raise ValueError(f'{tag}: mismatched package sidecar')
    if not re.fullmatch('[0-9a-f]{64}', meta.get('sha256', '')) or meta.get('size', 0) <= 0:
        raise ValueError(f'{tag}: invalid archive digest or size')
    if not meta.get('asset', '').endswith('.tar.xz') or meta.get('archiveRoot') != f'android-ndk-{tag}':
        raise ValueError(f'{tag}: invalid asset name or archive root')
    return meta


def generate(repository=REPOSITORY):
    packages = []
    with tempfile.TemporaryDirectory(prefix='ndk-index-') as temporary:
        for row in release_tags(repository):
            tag = row['tagName']
            with tempfile.TemporaryDirectory(dir=temporary) as folder:
                meta = load_metadata(tag, folder, repository)
            packages.append({
                'id': f"ndk-{meta['version']}", 'kind': 'ndk', 'version': meta['version'],
                'label': meta['label'], 'url': f"https://github.com/{repository}/releases/download/{tag}/{meta['asset']}",
                'sha256': meta['sha256'], 'size': meta['size'], 'archiveRoot': meta['archiveRoot'],
                'minApi': meta['minApi'], 'expandedSize': meta['expandedSize'],
                'prerelease': bool(meta['prerelease']), 'source': meta['source'],
                'upstream': meta['upstream'], 'build': meta['build'],
            })
    packages.sort(key=lambda entry: version_key(entry['version']), reverse=True)
    return {'format': 1, 'repository': repository, 'packages': packages}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--repository', default=os.environ.get('GITHUB_REPOSITORY', REPOSITORY))
    parser.add_argument('--output', default=str(ROOT / 'index.json'))
    args = parser.parse_args()
    Path(args.output).write_text(json.dumps(generate(args.repository), indent=2, ensure_ascii=False) + '\n')


if __name__ == '__main__':
    main()
