"""Assemble an NDK tree with Android aarch64 host tools."""
import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tarfile
import zipfile

from .archive import create
from .elf import audit_tree
from .sources import WORK, checked, host_arch
from .upstream import fetch


def is_elf(path):
    try:
        with path.open('rb') as stream:
            return stream.read(4) == b'\x7fELF'
    except (OSError, IsADirectoryError):
        return False


def remove_elfs(folder):
    for path in Path(folder).rglob('*'):
        if path.is_file() and not path.is_symlink() and is_elf(path):
            path.unlink()


def copy_files(source, destination):
    source, destination = Path(source), Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    for path in source.iterdir():
        target = destination / path.name
        if path.is_symlink():
            if target.exists() or target.is_symlink():
                target.unlink()
            target.symlink_to(os.readlink(path))
        elif path.is_file():
            if target.exists() or target.is_symlink():
                target.unlink()
            shutil.copy2(path, target)


def safe_extract_ndk(archive, destination, top):
    destination = Path(destination).resolve()
    root = destination / top
    with zipfile.ZipFile(archive) as source:
        entries = source.infolist()
        if not entries:
            raise ValueError('empty NDK archive')
        for entry in entries:
            rel = Path(entry.filename)
            if rel.is_absolute() or '..' in rel.parts or not rel.parts or rel.parts[0] != top:
                raise ValueError('untrusted NDK archive layout')
            path = destination.joinpath(*rel.parts)
            mode = entry.external_attr >> 16
            if entry.is_dir():
                path.mkdir(parents=True, exist_ok=True)
                path.chmod(0o755)
            elif stat.S_ISLNK(mode):
                target = source.read(entry).decode('utf-8')
                resolved = (path.parent / target).resolve()
                if not resolved.is_relative_to(root):
                    raise ValueError(f'NDK symlink escapes package: {entry.filename}')
                path.parent.mkdir(parents=True, exist_ok=True)
                path.symlink_to(target)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                with source.open(entry) as input_stream, path.open('wb') as output_stream:
                    shutil.copyfileobj(input_stream, output_stream)
                path.chmod((mode & 0o777) or 0o644)


def extract_hosts(archive, destination):
    with tarfile.open(archive, 'r:gz') as source:
        source.extractall(destination, filter='data')
    return Path(destination) / 'hosts'


def symlink_alias(path, target):
    path = Path(path)
    if path.exists() or path.is_symlink():
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
    path.symlink_to(target, target_is_directory=True)


def rename_host_dirs(root, old, new):
    for parent in ('toolchains/llvm/prebuilt', 'prebuilt', 'shader-tools'):
        folder = root / parent
        source, target = folder / old, folder / new
        if source.exists():
            if target.exists() or target.is_symlink():
                raise FileExistsError(target)
            source.rename(target)
        if not target.is_dir():
            continue
        symlink_alias(folder / 'linux-x86_64', new)


def assemble(tag, output, llvm=None, hosts=None, work=WORK, force_custom=False):
    item = checked(tag)
    arch = 'x86_64' if force_custom else host_arch(item)
    upstream = fetch(item, Path(work), arch)
    top = f'android-ndk-{tag}'
    stage = Path(work) / 'assemble' / tag
    if stage.exists():
        raise FileExistsError(f'assembly directory already exists: {stage}')
    stage.mkdir(parents=True)
    safe_extract_ndk(upstream, stage, top)
    root = stage / top
    if arch == 'arm64':
        rename_host_dirs(root, 'linux-arm64', 'linux-aarch64')
    else:
        if not llvm or not hosts:
            raise ValueError('custom NDK assembly requires LLVM and host artifacts')
        toolchain_parent = root / 'toolchains/llvm/prebuilt'
        toolchain = toolchain_parent / 'linux-x86_64'
        llvm_bin = Path(llvm) / 'bin'
        if not llvm_bin.is_dir():
            raise ValueError('missing custom LLVM binaries')
        lock = json.loads((Path(llvm) / 'lock.json').read_bytes())
        major = lock['version'].split('.', 1)[0]
        remove_elfs(toolchain / 'bin')
        copy_files(llvm_bin, toolchain / 'bin')
        host_root = extract_hosts(hosts, stage)
        prebuilt = root / 'prebuilt/linux-x86_64/bin'
        shader = root / 'shader-tools/linux-x86_64'
        remove_elfs(prebuilt)
        copy_files(host_root / 'bin', prebuilt)
        remove_elfs(shader)
        copy_files(host_root / 'shaders', shader)
        if (host_root / 'bin/yasm').exists():
            shutil.copy2(host_root / 'bin/yasm', toolchain / 'bin/yasm')
        versioned_clang = toolchain / 'bin' / f'clang-{major}'
        current_clang = toolchain / 'bin/clang'
        if versioned_clang.exists() or versioned_clang.is_symlink():
            versioned_clang.unlink()
        shutil.copy2(current_clang, versioned_clang)
        for alias in ('clang', 'clang++', 'clang-cpp', f'clang++-{major}', f'clang-cpp-{major}'):
            path = toolchain / 'bin' / alias
            if path.exists() or path.is_symlink():
                path.unlink()
            path.symlink_to(versioned_clang.name)
        # The original NDK bundles x86_64 helper libraries and a Python runtime.
        # Those cannot be launched on Android and the custom LLDB is built without Python.
        resources = toolchain / 'lib/clang'
        resource_copy = stage / 'clang-resources'
        if resources.exists():
            shutil.move(resources, resource_copy)
            for version_dir in resource_copy.iterdir():
                host_libs = version_dir / 'lib/linux'
                if not host_libs.is_dir():
                    continue
                for host in ('x86_64', 'i386', 'arm', 'aarch64', 'riscv64'):
                    path = host_libs / host
                    if path.is_dir():
                        shutil.rmtree(path)
                for path in host_libs.glob('*.so*'):
                    if '-android.' not in path.name:
                        path.unlink()
        for name in ('lib', 'lib64', 'musl', 'python3'):
            path = toolchain / name
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            elif path.exists() or path.is_symlink():
                path.unlink()
        if resource_copy.exists():
            (toolchain / 'lib').mkdir()
            shutil.move(resource_copy, toolchain / 'lib/clang')
        license_root = root / 'licenses/aide-plus-host-tools'
        if (host_root / 'licenses').is_dir():
            shutil.copytree(host_root / 'licenses', license_root, dirs_exist_ok=True)
        source_root = root / 'sources/aide-plus-host-tools'
        if (host_root / 'sources').is_dir():
            shutil.copytree(host_root / 'sources', source_root, dirs_exist_ok=True)
        if (host_root / 'host-revisions.json').is_file():
            shutil.copy2(host_root / 'host-revisions.json', source_root / 'host-revisions.json')
        (root / 'NOTICE-AIDE-PLUS.txt').write_text(
            'This NDK package is based on the verified Google Linux archive.\n'
            'The AIDE+ Linux host programs were rebuilt for Android aarch64 from the '
            'AOSP revisions recorded in sources/aide-plus-host-tools/host-revisions.json.\n'
            'Their source archives and license texts are kept under sources/ and licenses/.\n'
            'linux-x86_64 is a compatibility symlink to linux-aarch64 for NDK scripts.\n')
        rename_host_dirs(root, 'linux-x86_64', 'linux-aarch64')
        copied_toolchain = root / 'toolchains/llvm/prebuilt/linux-aarch64'
        for parent in ('toolchains/llvm/prebuilt/linux-aarch64/bin',
                       'prebuilt/linux-aarch64/bin', 'shader-tools/linux-aarch64'):
            audit_tree(root / parent, 'readelf', min_api=28)
    asset = f'ndk-{tag}-aarch64-linux-android.tar.xz'
    output = Path(output)
    facts = create(root, output, top)
    if facts['size'] >= 2 * 1024**3:
        raise ValueError('package exceeds GitHub asset size limit')
    revision = item['revision'] + ('-' + tag.partition('-')[2] if '-' in tag else '')
    meta = {
        'tag': tag, 'kind': 'ndk', 'version': revision, 'label': f'NDK {tag}',
        'asset': asset, 'archiveRoot': top, 'minApi': 28,
        'hostArch': arch, 'directOfficialArm64': arch == 'arm64',
        'prerelease': item['prerelease'], 'upstream': {
            'url': item[arch]['url'], 'sha1': item[arch]['sha1'], 'size': item[arch]['size']},
        'source': f"Google Android NDK {tag}; official {arch} archive SHA-1 verified",
        'build': {'packager': os.environ.get('GITHUB_SHA') or subprocess.check_output(
            ['git', 'rev-parse', 'HEAD'], text=True).strip(),
                  'date': os.environ.get('BUILD_DATE', __import__('datetime').date.today().isoformat())},
        **facts,
    }
    if arch == 'x86_64':
        meta['llvm'] = lock
        meta['hostRevisions'] = json.loads((host_root / 'host-revisions.json').read_bytes())
    sidecar = Path(str(output) + '.json')
    sidecar.write_text(json.dumps(meta, indent=2, sort_keys=True) + '\n')
    return meta


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('tag')
    parser.add_argument('--llvm')
    parser.add_argument('--hosts')
    parser.add_argument('--force-custom', action='store_true')
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    print(json.dumps(assemble(args.tag, args.output, args.llvm, args.hosts,
                              force_custom=args.force_custom), indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
