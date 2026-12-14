"""Resolve AOSP revisions from a verified Linux NDK, never from branch heads."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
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


def resolve(version, info, manifest):
    projects = {p.get('name'): p.get('revision') for p in ET.fromstring(manifest).findall('project')}
    project, android = (projects['toolchain/' + k] for k in ('llvm-project', 'llvm_android'))
    if not all(re.fullmatch(HEX, rev) for rev in (project, android)):
        raise ValueError('Unpinned manifest')
    base = re.search(r'Base revision: \[(' + HEX + r')\]', info)
    rev = re.search(r'based on (r\d+[a-z]?\d*)\b', version)
    if not base or not rev or not re.fullmatch(r'\d+\.\d+\.\d+', version.splitlines()[0]):
        raise ValueError('Missing Clang version or base revision')
    links = re.findall(re.escape(AOSP) + r'toolchain/llvm_android/\+/(' + HEX + r')/patches/([^)]+)', info)
    if (not links or len(links) != info.count('/patches/') or
            any(commit != android or not re.fullmatch(r'(?:cherry/)?[\w.+-]+\.patch', p) for commit, p in links)):
        raise ValueError('Unexpected Clang patch reference')
    return dict(base=base[1], project=project, android=android, revision=rev[1],
                version=version.splitlines()[0], patches=sorted(p for _, p in links))


def ordered(lock, metadata):
    svn = int(re.match(r'r(\d+)', lock['revision'])[1])
    result = []
    for entry in metadata:
        span = entry['version_range']
        if (span.get('from') or 0) <= svn < (span.get('until') or float('inf')) and 'android' in entry['platforms']:
            result.append(entry['rel_patch_path'])
    if sorted(result) != lock['patches'] or len(set(result)) != len(result):
        raise ValueError('PATCHES.json differs from clang_source_info.md')
    return result


def prepare(tag):
    item = checked(tag)
    path = fetch(item, WORK)
    prefix = f'android-ndk-{tag}/toolchains/llvm/prebuilt/linux-x86_64/'
    with zipfile.ZipFile(path) as z:
        manifests = [n for n in z.namelist() if re.fullmatch(re.escape(prefix) + r'(?:aosp_)?manifest_\d+.xml', n)]
        if not manifests:
            raise ValueError('Missing pinned LLVM manifest: ' + tag)
        lock = resolve(z.read(prefix + 'AndroidVersion.txt').decode(), z.read(prefix + 'clang_source_info.md').decode(),
                       z.read(sorted(manifests)[0]))
    (WORK / 'lock.json').write_text(json.dumps(lock, indent=2) + '\n')
    print(tag, lock['revision'], lock['project'], len(lock['patches']), 'patches')
    # Keep the bootstrap compiler independent of the target NDK revision.
    bootstrap = checked('r29') if tag != 'r29' else item
    compiler = fetch(bootstrap, WORK) if item != bootstrap else path
    subprocess.run(['unzip', '-q', '-o', compiler, '-d', WORK / 'bootstrap'], check=True)
    key = hashlib.sha256((WORK / 'lock.json').read_bytes() + (ROOT / 'scripts/llvm.sh').read_bytes()
                         + Path(__file__).read_bytes() + bootstrap['x86_64']['sha1'].encode()).hexdigest()
    if 'GITHUB_OUTPUT' in os.environ:
        with open(os.environ['GITHUB_OUTPUT'], 'a') as out:
            print('key=' + key, file=out)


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
    patches = scripts / 'patches'
    names = ordered(lock, json.loads((patches / 'PATCHES.json').read_bytes()))
    checkout('toolchain/llvm-project', lock['project'], tree)
    for name in names:
        print(name, flush=True)
        subprocess.run(['patch', '--batch', '--forward', '-p1', '-i', (patches / name).resolve()], cwd=tree, check=True)


def hosts(tag):
    item = checked(tag)
    path = fetch(item, WORK)
    projects = ['toolchain/make']
    with zipfile.ZipFile(path) as z:
        if any(n.endswith('/bin/yasm') for n in z.namelist()):
            projects.append('toolchain/yasm')
        if any(n.endswith('/glslc') for n in z.namelist()):
            projects.extend('platform/external/shaderc/' + name for name in ('shaderc', 'spirv-headers', 'spirv-tools', 'glslang'))
    revs = {name: checkout(name, 'refs/tags/ndk-' + tag, WORK / 'src' / name.split('/')[-1]) for name in projects}
    (WORK / 'host-revisions.json').write_text(json.dumps(revs, indent=2) + '\n')


if __name__ == '__main__':
    {'prepare': prepare, 'llvm': llvm, 'hosts': hosts}[sys.argv[1]](*sys.argv[2:])
