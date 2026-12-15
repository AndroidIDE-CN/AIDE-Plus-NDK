"""Regenerate index.json from this repository's published Release assets."""
import argparse
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from .upstream import BASE, ROOT, TAG

REPOSITORY = 'AndroidIDE-CN/AIDE-Plus-NDK'


def gh_json(*args):
    return json.loads(subprocess.check_output(['gh', *args], text=True))


def version_key(value):
    match = re.fullmatch(r'([0-9]+(?:\.[0-9]+){2,3})(?:-(alpha|beta|rc)([0-9]+))?', value)
    if not match:
        raise ValueError(f'invalid NDK version: {value}')
    numbers = tuple(int(part) for part in match[1].split('.'))
    kind = {'alpha': -1, 'beta': 0, 'rc': 1, None: 2}[match[2]]
    return (*numbers, *([-1] if len(numbers) == 3 else []), kind, int(match[3] or 0))


def release_tags(repository=REPOSITORY):
    rows = gh_json('release', 'list', '--repo', repository, '--limit', '1000',
                   '--json', 'tagName,isPrerelease,isDraft')
    return [row for row in rows if not row['isDraft'] and re.fullmatch(TAG, row['tagName'])]


def validate(index, repository=REPOSITORY):
    try:
        _validate(index, repository)
    except (AttributeError, KeyError, TypeError) as error:
        raise ValueError(f'Invalid index field: {error}') from error


def _validate(index, repository):
    if (type(index['format']) is not int or index['format'] != 1 or index['repository'] != repository
            or not isinstance(index['packages'], list)):
        raise ValueError('Invalid index header')
    ids = set()
    urls = set()
    previous = None
    for entry in index['packages']:
        if ({'directoryName', 'nestedZip', 'repairTextLinks', 'ollvm'}.intersection(entry)
                or entry.get('companions') != [] or entry['url'] in urls):
            raise ValueError('Unsupported package field, companions or duplicate URL')
        urls.add(entry['url'])
        tag = entry['archiveRoot'].removeprefix('android-ndk-')
        match = re.fullmatch(TAG, tag)
        if not match or entry['archiveRoot'] != 'android-ndk-' + tag:
            raise ValueError('Invalid NDK root')
        key = version_key(entry['version'])
        if previous is not None and previous <= key:
            raise ValueError('Versions must be unique and descending')
        previous = key
        if (entry['id'] != 'ndk-' + tag or entry['id'] in ids or entry['kind'] != 'ndk'
                or entry['label'] != 'NDK ' + tag or not entry['source'].strip()):
            raise ValueError(f'{tag}: invalid package identity')
        ids.add(entry['id'])
        if (int(match[1]) != key[0] or tag.partition('-')[2] != entry['version'].partition('-')[2]
                or entry['prerelease'] is not bool(match[3])):
            raise ValueError(f'{tag}: inconsistent revision or preview status')
        asset = f'ndk-{tag}-aarch64-linux-android.tar.xz'
        if (entry['url'] != f'https://github.com/{repository}/releases/download/{tag}/{asset}'
                or not re.fullmatch('[0-9a-f]{64}', entry['sha256'])):
            raise ValueError(f'{tag}: invalid URL or digest')
        if (any(type(entry[k]) is not int or entry[k] <= 0 for k in ('size', 'expandedSize', 'minApi'))
                or max(entry['size'], entry['expandedSize']) > 16 * 1024**3 or entry['minApi'] not in range(26, 29)):
            raise ValueError(f'{tag}: invalid size or API')
        upstream = entry['upstream']
        if (upstream['url'] not in {f'{BASE}android-ndk-{tag}-linux{s}.zip' for s in ('', '-x86_64', '-arm64')}
                or not re.fullmatch('[0-9a-f]{40}', upstream['sha1'])
                or type(upstream['size']) is not int or upstream['size'] <= 0):
            raise ValueError(f'{tag}: invalid Google archive')
        build = entry['build']
        if (not re.fullmatch('[0-9a-f]{40}', build['packager'])
                or date.fromisoformat(build['date']).isoformat() != build['date']):
            raise ValueError(f'{tag}: invalid build')


def verify_assets(tag, meta, sidecar, assets):
    expected = f'ndk-{tag}-aarch64-linux-android.tar.xz'
    if meta['asset'] != expected or sidecar.name != expected + '.json':
        raise ValueError(f'{tag}: unexpected asset name')
    for name, size, digest in ((expected, meta['size'], meta['sha256']),
                               (sidecar.name, sidecar.stat().st_size, hashlib.sha256(sidecar.read_bytes()).hexdigest())):
        matches = [a for a in assets if a['name'] == name]
        if (len(matches) != 1 or matches[0]['state'] != 'uploaded' or matches[0]['size'] != size
                or matches[0].get('digest') != 'sha256:' + digest):
            raise ValueError(f'{tag}: release asset mismatch: {name}')


def load_metadata(tag, folder, repository=REPOSITORY):
    subprocess.run(['gh', 'release', 'download', tag, '--repo', repository,
                    '--pattern', '*.tar.xz.json', '--dir', str(folder)], check=True)
    files = list(Path(folder).glob('*.tar.xz.json'))
    if len(files) != 1:
        raise ValueError(f'{tag}: expected one NDK sidecar, found {len(files)}')
    meta = json.loads(files[0].read_bytes())
    if meta.get('tag') != tag or meta.get('kind') != 'ndk':
        raise ValueError(f'{tag}: mismatched package sidecar')
    release = gh_json('api', f'repos/{repository}/releases/tags/{tag}')
    if release['draft'] or release['prerelease'] is not meta['prerelease'] or release['tag_name'] != tag:
        raise ValueError(f'{tag}: inconsistent release status')
    verify_assets(tag, meta, files[0], release['assets'])
    return meta


def generate(repository=REPOSITORY):
    packages = []
    with tempfile.TemporaryDirectory(prefix='ndk-index-') as temporary:
        for row in release_tags(repository):
            tag = row['tagName']
            with tempfile.TemporaryDirectory(dir=temporary) as folder:
                meta = load_metadata(tag, folder, repository)
            packages.append({
                'id': 'ndk-' + tag, 'kind': 'ndk', 'version': meta['version'],
                'label': meta['label'], 'url': f"https://github.com/{repository}/releases/download/{tag}/{meta['asset']}",
                'sha256': meta['sha256'], 'size': meta['size'], 'archiveRoot': meta['archiveRoot'],
                'minApi': meta['minApi'], 'expandedSize': meta['expandedSize'],
                'prerelease': meta['prerelease'], 'source': meta['source'], 'companions': [],
                'upstream': meta['upstream'], 'build': meta['build'],
            })
    packages.sort(key=lambda entry: version_key(entry['version']), reverse=True)
    index = {'format': 1, 'repository': repository, 'packages': packages}
    validate(index, repository)
    return index


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--repository', default=os.environ.get('GITHUB_REPOSITORY', REPOSITORY))
    parser.add_argument('--output', default=str(ROOT / 'index.json'))
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    if args.check:
        validate(json.loads(Path(args.output).read_bytes()), args.repository)
    else:
        Path(args.output).write_text(json.dumps(generate(args.repository), indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
