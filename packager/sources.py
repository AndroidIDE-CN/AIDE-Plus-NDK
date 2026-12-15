"""Resolve AOSP revisions from a verified Linux NDK, never from branch heads."""
import hashlib
import base64
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

from .upstream import ROOT, catalog, fetch

WORK = Path('.work')
HEX = '[a-f0-9]{40}'
AOSP = 'https://android.googlesource.com/'


def checked(tag):
    item = catalog()[tag]
    for lock in json.loads((ROOT / 'versions.json').read_text())['initial']:
        if tag == lock['tag'] and lock != item:
            raise ValueError('Upstream changed, review versions.json: ' + tag)
    return item


def host_arch(item):
    # The official r31 beta uses musl, not the Android system linker.
    if item.get('arm64', {}).get('sha1') == 'be1d2d5505fcee614bb81e43b77abf06b8751be3':
        return 'x86_64'
    return 'arm64' if item.get('arm64') else 'x86_64'


def legacy_patches(android):
    url = f'{AOSP}toolchain/llvm_android/+/{android}/patches/PATCHES.json?format=TEXT'
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=90) as stream:
                return json.loads(base64.b64decode(stream.read()))
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise
            time.sleep(3 * (attempt + 1))


def resolve(version, info, manifest, legacy_metadata=None):
    projects = {p.get('name'): p.get('revision') for p in ET.fromstring(manifest).findall('project')}
    split = 'toolchain/llvm-project' not in projects
    project = projects.get('toolchain/llvm' if split else 'toolchain/llvm-project', '')
    android = projects.get('toolchain/llvm_android', '')
    if not all(re.fullmatch(HEX, rev) for rev in (project, android)):
        raise ValueError('Unpinned manifest')
    base = re.search(r'Base revision: \[(' + HEX + r')\]', info)
    rev = re.search(r'based on (r\d+[a-z]?\d*)\b', version)
    if not rev or not re.fullmatch(r'\d+\.\d+\.\d+', version.splitlines()[0]):
        raise ValueError('Missing Clang version')
    major = int(version.split('.')[0])
    if major <= 9:
        if split != (major < 9):
            raise ValueError('Unexpected legacy LLVM manifest layout')
        components = {name: projects.get('toolchain/' + name, '') for name in ('llvm', 'clang', 'lld')} if split else {}
        if not all(re.fullmatch(HEX, sha) for sha in components.values()):
            raise ValueError('Unpinned split LLVM project')
        # Before PATCHES.json these exact AOSP trees contain the Android changes.
        return dict(project=project, android=android, revision=rev[1], version=version.splitlines()[0],
                    components=components, patches=[])
    if not info and version.split('.')[0] in ('11', '12'):
        if legacy_metadata is None:
            legacy_metadata = legacy_patches(android)
        return dict(project=project, android=android, revision=rev[1], version=version.splitlines()[0],
                    patches=sorted(active_patches(rev[1], legacy_metadata)))
    if not base:
        raise ValueError('Missing Clang version or base revision')
    links = re.findall(re.escape(AOSP) + r'toolchain/llvm_android/\+/(' + HEX + r')/patches/([^)]+)', info)
    if (not links or len(links) != info.count('/patches/') or
            any(commit != android or not re.fullmatch(r'(?:cherry/)?[\w.+-]+\.patch', p) for commit, p in links)):
        raise ValueError('Unexpected Clang patch reference')
    return dict(base=base[1], project=project, android=android, revision=rev[1],
                version=version.splitlines()[0], patches=sorted(p for _, p in links))


def active_patches(revision, metadata):
    svn = int(re.match(r'r(\d+)', revision)[1])
    result = []
    for entry in metadata:
        span = entry.get('version_range') or {'from': entry['start_version'], 'until': entry['end_version']}
        if (span.get('from') or 0) <= svn < (span.get('until') or float('inf')) and 'android' in entry.get('platforms', ['android']):
            path = entry['rel_patch_path']
            if not re.fullmatch(r'(?:cherry/)?[\w.+-]+\.patch', path):
                raise ValueError('Invalid patch path')
            result.append(path)
    if not result or len(set(result)) != len(result):
        raise ValueError('Empty or duplicate Android patch list')
    return result


def ordered(lock, metadata):
    result = active_patches(lock['revision'], metadata)
    # Some old Markdown links omitted cherry/ for patches with non-hash names.
    expected = [p if p in result else 'cherry/' + p for p in lock['patches']]
    if sorted(result) != sorted(expected):
        raise ValueError('PATCHES.json differs from clang_source_info.md')
    return result


def prepare(tag):
    item = checked(tag)
    arch = 'x86_64' if os.environ.get('FORCE_CUSTOM') == 'true' else host_arch(item)
    path = fetch(item, WORK, arch)
    host_name = 'linux-arm64' if arch == 'arm64' else 'linux-x86_64'
    prefix = f'android-ndk-{tag}/toolchains/llvm/prebuilt/{host_name}/'
    with zipfile.ZipFile(path) as z:
        manifests = [n for n in z.namelist() if re.fullmatch(re.escape(prefix) + r'(?:aosp_)?manifest_\d+.xml', n)]
        if not manifests:
            raise ValueError('Missing pinned LLVM manifest: ' + tag)
        manifest = next((n for n in manifests if '/manifest_' in n), manifests[0])
        info = prefix + 'clang_source_info.md'
        lock = resolve(z.read(prefix + 'AndroidVersion.txt').decode(), z.read(info).decode() if info in z.namelist() else '',
                       z.read(manifest))
    lock['host_arch'] = arch
    lock['official_arm64'] = arch == 'arm64'
    (WORK / 'lock.json').write_text(json.dumps(lock, indent=2) + '\n')
    print(tag, lock['revision'], lock['project'], len(lock['patches']), 'patches')
    # Official ARM64 packages are evaluated and repacked as-is. Custom builds
    # use a stable x86_64 NDK as their native code generator.
    bootstrap = None if arch == 'arm64' else (checked('r29') if tag != 'r29' else item)
    if bootstrap:
        compiler = fetch(bootstrap, WORK) if item != bootstrap else path
        subprocess.run(['unzip', '-q', '-o', compiler, '-d', WORK / 'bootstrap'], check=True)
    source_arch = 'x86_64' if bootstrap else arch
    key = hashlib.sha256((WORK / 'lock.json').read_bytes() + (ROOT / 'scripts/llvm.sh').read_bytes()
                         + Path(__file__).read_bytes() + (bootstrap or item)[source_arch]['sha1'].encode()).hexdigest()
    if 'GITHUB_OUTPUT' in os.environ:
        with open(os.environ['GITHUB_OUTPUT'], 'a') as out:
            print('key=' + key, file=out)
            print('direct=' + str(arch == 'arm64').lower(), file=out)


def route(tag, force_custom=False):
    item = checked(tag)
    arch = 'x86_64' if force_custom else host_arch(item)
    direct = arch == 'arm64'
    if 'GITHUB_OUTPUT' in os.environ:
        with open(os.environ['GITHUB_OUTPUT'], 'a') as out:
            print('direct=' + str(direct).lower(), file=out)
            print('arch=' + ('arm64' if direct else 'x86_64'), file=out)
    print(tag, 'official arm64 package' if direct else 'custom bionic build')


def checkout(project, ref, dest):
    if not (re.fullmatch(HEX, ref) or re.fullmatch(r'refs/tags/ndk-r\d+[a-z]?(?:-(?:beta|rc)\d+)?', ref)):
        raise ValueError(ref)
    subprocess.run(['git', 'init', '-q', dest], check=True)
    git = ['git', '-C', dest]
    subprocess.run(git + ['fetch', '--depth=1', '--no-tags', AOSP + project, ref], check=True)
    subprocess.run(git + ['checkout', '-q', '--detach', 'FETCH_HEAD'], check=True)
    commit = subprocess.check_output(git + ['rev-parse', 'HEAD'], text=True).strip()
    if re.fullmatch(HEX, ref) and commit != ref:
        raise ValueError('AOSP commit mismatch')
    print(project, ref, commit, flush=True)
    return commit


def llvm():
    lock = json.loads((WORK / 'lock.json').read_bytes())
    tree = WORK / 'llvm-project'
    scripts = WORK / 'llvm_android'
    checkout('toolchain/llvm_android', lock['android'], scripts)
    version_path = scripts / 'src/llvm_android/android_version.py'
    if not version_path.is_file():
        version_path = scripts / 'android_version.py'
    version_file = version_path.read_text()
    checks = [('_svn_revision', lock['revision'])]
    if int(lock['version'].split('.')[0]) >= 17:
        checks.append(('_git_sha', lock['base']))
    else:
        checks.append(('_patch_level', lock['version'].split('.')[2]))
    for key, value in checks:
        if 'components' in lock:
            key = key.lstrip('_')
        if not re.search(rf'''(?m)^{key}\s*=\s*['"]{re.escape(value)}['"]''', version_file):
            raise ValueError(f'NDK metadata and llvm_android disagree on {key}')
    if lock.get('components'):
        for name, sha in lock['components'].items():
            checkout('toolchain/' + name, sha, tree / name)
        return
    if 'components' in lock:
        checkout('toolchain/llvm-project', lock['project'], tree)
        return
    patches = scripts / 'patches'
    names = ordered(lock, json.loads((patches / 'PATCHES.json').read_bytes()))
    checkout('toolchain/llvm-project', lock['project'], tree)
    for name in names:
        print(name, flush=True)
        subprocess.run(['patch', '--batch', '--forward', '-p1', '-i', (patches / name).resolve()], cwd=tree, check=True)


def make_source(version):
    hashes = {'3.81': '16b77de9f013bcd536b7bc1efbe314223aedfe250f9063e33cbb4dfd347215a2',
              '4.2.1': 'e40b8f018c1da64edd1cc9a6fce5fa63b2e707e404e20cad91fbae337c98a5b7',
              '4.3': 'e05fdde47c5f7ca45cb697e973894ff4f5d79e13b750ed57d7b66d8defc78e19'}
    number = version.removeprefix('GNU Make ')
    if number not in hashes or version != 'GNU Make ' + number:
        raise ValueError('Unpinned GNU make: ' + version)
    sha = hashes[number]
    archive = WORK / f'make-{number}.tar.gz'
    url = 'https://ftp.gnu.org/gnu/make/' + archive.name
    with urllib.request.urlopen(url, timeout=120) as stream:
        archive.write_bytes(stream.read())
    if hashlib.sha256(archive.read_bytes()).hexdigest() != sha:
        raise ValueError('Wrong GNU make SHA-256')
    with tarfile.open(archive) as tar:
        tar.extractall(WORK / 'src', filter='data')
    (WORK / 'src' / f'make-{number}').rename(WORK / 'src/make')
    return dict(url=url, sha256=sha)


def hosts(tag):
    item = checked(tag)
    path = fetch(item, WORK)
    version = (WORK / 'hosts/versions/make').read_text().strip()
    projects = ['toolchain/make'] if version == 'GNU Make 4.3.90' else []
    with zipfile.ZipFile(path) as z:
        if any(n.endswith('/bin/aarch64-linux-android-as') for n in z.namelist()):
            projects.append('toolchain/binutils')
        if any(n.endswith('/bin/yasm') for n in z.namelist()):
            projects.append('toolchain/yasm')
        if any(n.endswith('/glslc') for n in z.namelist()):
            projects.extend('platform/external/shaderc/' + name for name in ('shaderc', 'spirv-headers', 'spirv-tools', 'glslang'))
    # AOSP did not publish separate tags for these two package hotfixes.
    host_tag = {'r17c': 'r17b', 'r22b': 'r22'}.get(tag, tag)
    revs = {name: checkout(name, 'refs/tags/ndk-' + host_tag, WORK / 'src' / name.split('/')[-1]) for name in projects}
    revs['ndkTag'] = 'ndk-' + host_tag
    if 'toolchain/make' not in revs:
        revs['gnu/make'] = make_source(version)
    (WORK / 'host-revisions.json').write_text(json.dumps(revs, indent=2) + '\n')


if __name__ == '__main__':
    args = sys.argv[2:]
    if sys.argv[1] == 'route' and len(args) > 1:
        args[1] = args[1].lower() == 'true'
    {'prepare': prepare, 'route': route, 'llvm': llvm, 'hosts': hosts}[sys.argv[1]](*args)
