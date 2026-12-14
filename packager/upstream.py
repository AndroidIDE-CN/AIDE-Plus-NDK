"""Google SDK repository metadata and NDK ZIP integrity checks."""
import hashlib
import json
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

BASE = 'https://dl.google.com/android/repository/'
XML = BASE + 'repository2-3.xml'
TAG = r'r(\d+)([a-z]?)(-(?:beta|rc)\d+)?'
ROOT = Path(__file__).resolve().parents[1]


def parse(data):
    releases = {}
    for pkg in ET.fromstring(data).findall('remotePackage'):
        if not pkg.get('path', '').startswith('ndk;'):
            continue
        revision = pkg.get('path')[4:]
        for a in pkg.findall('archives/archive'):
            if a.findtext('host-os') != 'linux':
                continue
            name = a.findtext('complete/url', '')
            match = re.fullmatch(r'android-ndk-(' + TAG + r')-linux(-x86_64|-arm64)?\.zip', name)
            if not match or int(match[2]) < 17:
                continue
            arch = 'arm64' if match[5] == '-arm64' else 'x86_64'
            if a.findtext('host-arch') not in (('aarch64', 'arm64') if arch == 'arm64' else (None, 'x64', 'x86_64')):
                raise ValueError(name)
            if not re.fullmatch(r'\d+\.\d+\.\d+', revision) or revision.split('.')[0] != match[2]:
                raise ValueError(revision)
            tag = match[1]
            entry = releases.setdefault(tag, {'tag': tag, 'revision': revision, 'prerelease': bool(match[4])})
            sha = a.findtext('complete/checksum', '')
            size = int(a.findtext('complete/size'))
            if entry['revision'] != revision or arch in entry or not re.fullmatch('[0-9a-f]{40}', sha) or size <= 0:
                raise ValueError(f'Invalid or ambiguous archive: {tag} {arch}')
            entry[arch] = dict(url=BASE + name, size=size, sha1=sha)
    if not releases:
        raise ValueError('Missing NDK packages')
    return releases


def catalog():
    with urllib.request.urlopen(XML, timeout=90) as stream:
        return parse(stream.read())


def revision(text, release):
    fields = {}
    for line in text.splitlines():
        if '=' not in line or line.lstrip().startswith(('#', '!')):
            continue
        key, field = (v.strip() for v in line.split('=', 1))
        if key in fields:
            raise ValueError('Duplicate property: ' + key)
        fields[key] = field
    value = fields['Pkg.Revision']
    base = release['revision']
    tag = release['tag']
    suffix = tag.partition('-')[2]
    expected = base + ('-' + suffix if suffix else '')
    if (value.replace(' ', '-') != expected or fields.get('Pkg.BaseRevision', base) != base
            or fields.get('Pkg.ReleaseName', tag) != tag):
        raise ValueError(f'{tag}: unexpected source.properties {fields}')
    return value


def verify(path, release, arch='x86_64'):
    spec = release[arch]
    if path.stat().st_size != spec['size']:
        raise ValueError(f'Wrong size: {path}')
    with path.open('rb') as f:
        if hashlib.file_digest(f, 'sha1').hexdigest() != spec['sha1']:
            raise ValueError(f'Wrong SHA-1: {path}')
    with zipfile.ZipFile(path) as z:
        return revision(z.read(f"android-ndk-{release['tag']}/source.properties").decode(), release)


def fetch(release, folder, arch='x86_64'):
    spec = release[arch]
    path = folder / spec['url'].split('/')[-1]
    folder.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        tmp = path.with_suffix('.part')
        with urllib.request.urlopen(spec['url'], timeout=150) as stream, tmp.open('wb') as output:
            while chunk := stream.read(2**20):
                output.write(chunk)
                if output.tell() > spec['size']:
                    raise ValueError('Oversized ZIP')
        verify(tmp, release, arch)
        tmp.replace(path)
    else:
        verify(path, release, arch)
    return path


if __name__ == '__main__':
    print(json.dumps(catalog()[sys.argv[1]], indent=2))
