"""Assemble an NDK tree with Android aarch64 host tools."""
import argparse
from datetime import date
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tarfile
import zipfile

from .archive import create
from .elf import audit_file, exports, symbols
from .sources import WORK, checked, host_arch, resolve
from .upstream import fetch, revision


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


def trim_desktop(root, prebuilt, shader):
    omitted = ['host Python', 'LLDB Python bindings', 'desktop simpleperf']
    if (prebuilt / 'gdb').exists() or (prebuilt / 'gdb-orig').exists():
        omitted.append('host GDB')
    for pattern in ('python*', 'gdb*', 'gcore', 'pydoc', 'idle', 'smtpd.py', '2to3'):
        for path in prebuilt.glob(pattern):
            path.unlink()
    for path in (prebuilt.parent / 'lib').glob('python*'):
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
    for folder, pattern in ((prebuilt.parent / 'lib', 'libpython*'), (shader, 'libc++.so*')):
        for path in folder.glob(pattern):
            path.unlink()
    for path in (prebuilt.parent / 'lib').glob('libc++*.so*'):
        path.unlink()
    renderscript = root / 'toolchains/renderscript/prebuilt/linux-x86_64'
    if renderscript.is_dir():
        remove_elfs(renderscript)
        for link in renderscript.rglob('*'):
            if link.is_symlink() and not link.exists():
                link.unlink()
        omitted.append('RenderScript host tools')
    return omitted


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


def _normalize_ndk_symlink(top, filename, target, archive_names):
    if top != 'android-ndk-r23b':
        return target
    prefix = top + '/toolchains/llvm/prebuilt/linux-x86_64/'
    for triple in ('aarch64-linux-android', 'arm-linux-androideabi',
                   'i686-linux-android', 'x86_64-linux-android'):
        counterpart = prefix + 'bin/' + triple + '-as'
        original = '/buildbot/src/android/ndk-release-r23/out/linux/' + counterpart
        if filename == prefix + triple + '/bin/as' and target == original:
            if counterpart not in archive_names:
                raise ValueError('r23b assembler symlink target is absent from the package')
            return '../../bin/' + triple + '-as'
    return target


def safe_extract_ndk(archive, destination, top):
    destination = Path(destination).resolve()
    root = destination / top
    with zipfile.ZipFile(archive) as source:
        entries = source.infolist()
        if not entries:
            raise ValueError('empty NDK archive')
        archive_names = {entry.filename for entry in entries}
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
                upstream_target = source.read(entry).decode('utf-8')
                target = _normalize_ndk_symlink(top, entry.filename, upstream_target, archive_names)
                # r23b shipped four generated absolute buildbot links for
                # GNU as. Their intended targets are present in the archive;
                # normalize only these exact, verified upstream spellings
                # to package-relative links. All other
                # absolute or escaping links remain rejected below.
                if target != upstream_target:
                    expected = (path.parent / target).resolve().relative_to(destination).as_posix()
                    counterpart = source.getinfo(expected)
                    counterpart_mode = counterpart.external_attr >> 16
                    if stat.S_ISLNK(counterpart_mode) or counterpart.is_dir():
                        raise ValueError('r23b assembler link target is not a regular file')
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
    for folder in (root / 'toolchains/llvm/prebuilt', root / 'prebuilt', root / 'shader-tools',
                   *root.glob('toolchains/*-4.9/prebuilt')):
        source, target = folder / old, folder / new
        if source.exists():
            if target.exists() or target.is_symlink():
                raise FileExistsError(target)
            source.rename(target)
        if not target.is_dir():
            continue
        for alias in ('linux-x86_64', 'linux-arm64'):
            if (folder / alias).exists():
                raise FileExistsError(folder / alias)
            symlink_alias(folder / alias, new)


def android_scripts(root):
    init = root / 'build/core/init.mk'
    if init.is_file():
        # Android has no /bin/sh. Set this before any $(shell ...) calls;
        # GNU Make deliberately ignores SHELL from the environment.
        text = init.read_text()
        if not text.startswith('SHELL := /system/bin/sh\n'):
            init.write_text('SHELL := /system/bin/sh\n' + text)
    if init.is_file() and 'import_abi_metadata.py' in init.read_text():
        # r17 invoked a Python 2 generator unconditionally, even for C-only builds.
        abis = json.loads((root / 'meta/abis.json').read_bytes())
        groups = {'NDK_DEFAULT_ABIS': ('default', True), 'NDK_DEPRECATED_ABIS': ('deprecated', True),
                  'NDK_KNOWN_DEVICE_ABI32S': ('bitness', 32), 'NDK_KNOWN_DEVICE_ABI64S': ('bitness', 64)}
        lines = [key + ' := ' + ' '.join(sorted(a for a, meta in abis.items() if meta[field] == value))
                 for key, (field, value) in groups.items()]
        marker = ('$(eval $(subst %NEWLINE%,$(newline),$(shell $(HOST_PYTHON) \\\n'
                  '    $(BUILD_PY)/import_abi_metadata.py $(NDK_ROOT)/meta/abis.json)))')
        text = init.read_text()
        if text.count(marker) != 1:
            raise ValueError('unexpected legacy ABI import')
        init.write_text(text.replace(marker, '\n'.join(lines)))
    sanitizers = root / 'build/core/sanitizers.mk'
    if sanitizers.is_file() and 'ldflags_to_sanitizers.py' in sanitizers.read_text():
        text = sanitizers.read_text()
        marker = ('NDK_SANITIZERS := $(strip \\\n'
                  '    $(shell $(HOST_PYTHON) $(BUILD_PY)/ldflags_to_sanitizers.py \\\n'
                  '    $(NDK_APP_LDFLAGS) $(NDK_MODULES_LDFLAGS)))')
        if text.count(marker) != 1:
            raise ValueError('unexpected legacy sanitizer detection')
        # No sanitizer flags means an empty result without invoking Python.
        # Sanitizer-enabled builds retain the original per-module parser.
        text = text.replace(marker,
                            'ifneq (,$(filter -fsanitize=% -fno-sanitize=%,$(NDK_APP_LDFLAGS) $(NDK_MODULES_LDFLAGS)))\n'
                            + marker + '\nelse\nNDK_SANITIZERS :=\nendif')
        sanitizers.write_text(text)
    for path in root.glob('build/cmake/*toolchain.cmake'):
        # Android-host CMake reports Android, not Linux, even when uname is Linux.
        text = path.read_text().replace('if(CMAKE_HOST_SYSTEM_NAME STREQUAL Linux)',
                                        'if(CMAKE_HOST_SYSTEM_NAME STREQUAL Android)\n'
                                        '  set(ANDROID_HOST_TAG linux-aarch64)\n'
                                        'elseif(CMAKE_HOST_SYSTEM_NAME STREQUAL Linux)')
        # r24 delegates compiler discovery to CMake >= 3.21, which cannot
        # detect Android as an NDK host. Respect explicit project overrides.
        text = text.replace('elseif(CMAKE_VERSION VERSION_LESS "3.21")',
                            'elseif(CMAKE_HOST_SYSTEM_NAME STREQUAL Android OR CMAKE_VERSION VERSION_LESS "3.21")')
        path.write_text(text)
    for common in (root / 'build/tools/ndk_bin_common.sh', root / 'build/ndk-build'):
        if common.is_file():
            text = common.read_text().replace('arm64) HOST_ARCH=arm64;;', 'arm64|aarch64) HOST_ARCH=aarch64;;')
            if 'aarch64)' not in text:
                text = text.replace('case $HOST_ARCH in', 'case $HOST_ARCH in\n    arm64|aarch64) HOST_ARCH=aarch64;;')
            common.write_text(text)
    for path in (root / 'ndk-build', root / 'build/ndk-build', *root.glob('toolchains/llvm/prebuilt/linux-aarch64/bin/*-clang*')):
        if not path.is_file() or path.is_symlink():
            continue
        with path.open('rb') as f:
            shebang = f.readline(128).strip()
        if shebang in (b'#!/bin/sh', b'#!/usr/bin/env bash', b'#!/bin/bash'):
            path.write_bytes(b'#!/system/bin/sh\n' + path.read_bytes().split(b'\n', 1)[1])


def trim_shader_dependencies(folder, stubs):
    # AOSP shaderc links Android framework libraries even for the CLI. The
    # minimal bionic runtime lacks them. Keep any library actually imported.
    for path in folder.iterdir():
        if path.is_symlink() or not path.is_file() or not is_elf(path):
            continue
        output = subprocess.check_output(['readelf', '-Wd', '--dyn-syms', path], text=True)
        for name in ('libandroid.so', 'liblog.so'):
            if f'[{name}]' in output and not symbols(output, True).intersection(exports(stubs / name, 'readelf')):
                subprocess.run(['patchelf', '--page-size', '16384', '--remove-needed', name, path], check=True)


TRIPLES = {'aarch64-linux-android': 'aarch64-linux-android', 'arm-linux-androideabi': 'arm-linux-androideabi',
           'i686-linux-android': 'x86', 'x86_64-linux-android': 'x86_64'}


def install_binutils(root, tc, hosts, omitted):
    """Mirror each upstream prefix and its unprefixed triple/bin entry points."""
    prefix_dirs = []
    for triple, directory in TRIPLES.items():
        gcc = root / f'toolchains/{directory}-4.9/prebuilt/linux-x86_64'
        for folder in (gcc, tc):
            prefix = folder / 'bin' / (triple + '-')
            if not Path(str(prefix) + 'as').is_file():
                continue
            prefix_dirs.append((folder, triple))
            if folder == gcc:
                if Path(str(prefix) + 'gcc').exists() and 'GCC host drivers' not in omitted:
                    omitted.append('GCC host drivers')
                # lib/lib64 is the desktop GNU tools' C++ runtime, whereas
                # lib/gcc contains target libgcc/CRT and must be preserved.
                for name in ('bin', 'libexec', 'lib/bfd-plugins', 'lib/lib64'):
                    location = gcc / name
                    if location.is_dir() and not location.is_symlink():
                        shutil.rmtree(location)
                if 'desktop GNU C++ runtime and plugins' not in omitted:
                    omitted.append('desktop GNU C++ runtime and plugins')
                (gcc / 'bin').mkdir(exist_ok=True)
            # r22 also duplicates desktop C++ libraries beside each target's
            # bin aliases. Target libraries live in sysroot, not here.
            desktop_libs = folder / triple / 'lib64'
            for pattern in ('libc++.so*', 'libc++abi.so*'):
                for library in desktop_libs.glob(pattern):
                    library.unlink()
            native = hosts / 'binutils'
            if not (native / (triple + '-as')).is_file():
                raise ValueError(f'missing AOSP binutils: {triple}')
            for exe in native.glob(triple + '-*'):
                name = exe.name[len(triple)+1:]
                dest = folder / 'bin' / exe.name
                dest.unlink(missing_ok=True)
                if exe.is_symlink():
                    dest.symlink_to(os.readlink(exe))
                else:
                    shutil.copy2(exe, dest)
                short = folder / triple / 'bin' / name
                short.parent.mkdir(parents=True, exist_ok=True)
                symlink_alias(short, '../../bin/' + exe.name)
    return prefix_dirs


def api_stubs(root, tc):
    unified = tc / 'sysroot/usr/lib/aarch64-linux-android/28'
    return unified if unified.is_dir() else root / 'platforms/android-28/arch-arm64/usr/lib'


def audit_hosts(root, yasm=True, glslc=True, major=30):
    tc = root / 'toolchains/llvm/prebuilt/linux-aarch64'
    stubs = api_stubs(root, tc)
    bundled = {p.name: p for p in (tc / 'lib').glob('liblldb.so*') if p.is_file()}
    # Files under these exact roots are target inputs, not host tools.
    targets = [tc / 'lib/clang', tc / 'sysroot', root / 'simpleperf/bin/android',
               root / 'platforms', root / 'sysroot', root / 'sources/cxx-stl']
    # These are deployed to the target ABI, never executed by the host.
    targets.extend(root / f'prebuilt/android-{abi}/gdbserver' for abi in ('arm', 'arm64', 'x86', 'x86_64', 'mips', 'mips64'))
    # Legacy NDK Vulkan validation layers are copied into Android APKs.
    # Only these ABI-specific target libraries are exempt from host rules;
    # other files in the Vulkan source tree still receive the full audit.
    vulkan = root / 'sources/third_party/vulkan/src/build-android/jniLibs'
    for abi in ('armeabi-v7a', 'arm64-v8a', 'x86', 'x86_64', 'mips', 'mips64'):
        targets.extend((vulkan / abi).glob('libVkLayer_*.so'))
    for path in root.glob('toolchains/*/prebuilt/linux-aarch64/lib/gcc/*/4.9*'):
        targets.extend(path.rglob('crt*.o'))
    audited = set()
    for path in sorted(root.rglob('*')):
        if any(path.is_relative_to(d) for d in targets):
            continue
        if path.is_symlink():
            if not path.resolve().is_relative_to(root.resolve()) or not path.exists():
                raise ValueError(f'Invalid host alias: {path}')
        elif path.is_file() and audit_file(path, stubs=stubs, bundled=bundled):
            audited.add(path.resolve())
    required = [tc / 'bin/clang', root / 'prebuilt/linux-aarch64/bin/make']
    if major >= 18:
        required.append(tc / 'bin/ld.lld')
    if major >= 22:
        required.append(tc / 'bin/lldb')
    if major <= 23:
        for triple, directory in TRIPLES.items():
            folders = [tc] if major >= 19 else []
            if major <= 22:
                folders.append(root / f'toolchains/{directory}-4.9/prebuilt/linux-aarch64')
            for folder in folders:
                for tool in (['as'] if major == 23 else ['as', 'ld', 'ld.gold', 'ld.bfd', 'ar', 'strip']):
                    required.append(folder / 'bin' / (triple + '-' + tool))
    if yasm:
        required.append(root / 'prebuilt/linux-aarch64/bin/yasm')
    if glslc:
        required.append(root / 'shader-tools/linux-aarch64/glslc')
    for tool in required:
        if tool.resolve() not in audited or not os.access(tool, os.X_OK):
            raise ValueError(f'Missing host executable: {tool}')
    print(f'ELF: {len(audited)} Android ARM64 host files verified against API 28')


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
    pkg_version = revision((root / 'source.properties').read_text(), item)
    host = 'linux-arm64' if arch == 'arm64' else 'linux-x86_64'
    yasm = (root / 'prebuilt' / host / 'bin/yasm').is_file()
    glslc = (root / 'shader-tools' / host / 'glslc').is_file()
    omitted = []
    ndk_major = int(pkg_version.split('.')[0])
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
        manifest = next(toolchain.glob('manifest_*.xml'))
        info = toolchain / 'clang_source_info.md'
        expected = resolve((toolchain / 'AndroidVersion.txt').read_text(),
                           info.read_text() if info.exists() else '', manifest.read_bytes())
        if any(lock.get(k) != v for k, v in expected.items()):
            raise ValueError('LLVM build does not match the verified NDK manifest')
        major = lock['version'].split('.', 1)[0]
        host_root = extract_hosts(hosts, stage)
        prebuilt = root / 'prebuilt/linux-x86_64/bin'
        shader = root / 'shader-tools/linux-x86_64'
        omitted = trim_desktop(root, prebuilt, shader)
        if ndk_major <= 21:
            omitted += ['host LLDB', 'clang-tools-extra', 'sancov', 'sanstats', 'non-rebuilt desktop helper tools']
        # Save the upstream prefixes before removing the desktop ELFs.
        legacy = [p for p in (toolchain / 'bin').glob('*-as') if p.name[:-3] in TRIPLES]
        for path in (toolchain / 'bin').iterdir():
            if path not in legacy and not path.is_symlink() and path.is_file() and is_elf(path):
                path.unlink()
        copy_files(llvm_bin, toolchain / 'bin')
        install_binutils(root, toolchain, host_root, omitted)
        remove_elfs(prebuilt)
        copy_files(host_root / 'bin', prebuilt)
        remove_elfs(shader)
        (prebuilt.parent / 'lib/libyasm.a').unlink(missing_ok=True)
        if glslc:
            copy_files(host_root / 'shaders', shader)
            trim_shader_dependencies(shader, api_stubs(root, toolchain))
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
        for alias, target in {'ld.lld': 'lld', 'llvm-ranlib': 'llvm-ar', 'llvm-strip': 'llvm-objcopy',
                              'llvm-readelf': 'llvm-readobj', 'llvm-addr2line': 'llvm-symbolizer',
                              'llvm-lib': 'llvm-ar', 'clang-cl': 'clang', 'clang-tidy.real': 'clang-tidy'}.items():
            path = toolchain / 'bin' / alias
            if (toolchain / 'bin' / target).is_file() and not path.exists():
                symlink_alias(path, target)
        # The original NDK bundles x86_64 helper libraries and a Python runtime.
        # Those cannot be launched on Android and the custom LLDB is built without Python.
        resources = toolchain / 'lib/clang'
        if not resources.is_dir():
            resources = toolchain / 'lib64/clang'
        resource_copy = stage / 'clang-resources'
        if (toolchain / 'lib/gcc').is_dir():
            shutil.move(toolchain / 'lib/gcc', stage / 'gcc-targets')
        if resources.exists():
            shutil.move(resources, resource_copy)
        for name in ('lib', 'lib64', 'musl', 'python3'):
            path = toolchain / name
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            elif path.exists() or path.is_symlink():
                path.unlink()
        if resource_copy.exists():
            (toolchain / 'lib').mkdir()
            shutil.move(resource_copy, toolchain / 'lib/clang')
        copy_files(Path(llvm) / 'lib', toolchain / 'lib')
        if (stage / 'gcc-targets').exists():
            shutil.move(stage / 'gcc-targets', toolchain / 'lib/gcc')
        for obsolete in ('simpleperf/bin/linux', 'simpleperf/bin/windows', 'simpleperf/bin/darwin'):
            if (root / obsolete).is_dir():
                shutil.rmtree(root / obsolete)
        license_root = root / 'licenses/aide-plus-host-tools'
        license_root.mkdir(parents=True)
        shutil.copy2(Path(llvm) / 'LLVM-LICENSE.txt', license_root)
        if (host_root / 'licenses').is_dir():
            shutil.copytree(host_root / 'licenses', license_root, dirs_exist_ok=True)
        source_root = root / 'sources/aide-plus-host-tools'
        source_root.mkdir(parents=True)
        shutil.copy2(Path(llvm) / 'lock.json', source_root / 'llvm.json')
        shutil.copytree(host_root / 'versions', source_root / 'versions')
        if (host_root / 'sources').is_dir():
            shutil.copytree(host_root / 'sources', source_root, dirs_exist_ok=True)
        if (host_root / 'host-revisions.json').is_file():
            shutil.copy2(host_root / 'host-revisions.json', source_root / 'host-revisions.json')
        (root / 'NOTICE-AIDE-PLUS.txt').write_text(
            'This NDK package is based on the verified Google Linux archive.\n'
            'The AIDE+ Linux host programs were rebuilt for Android aarch64 from the '
            'source revisions recorded in sources/aide-plus-host-tools/host-revisions.json.\n'
            'Their source archives and license texts are kept under sources/ and licenses/.\n'
            'linux-x86_64 is a compatibility symlink to linux-aarch64 for NDK scripts.\n')
        rename_host_dirs(root, 'linux-x86_64', 'linux-aarch64')
    android_scripts(root)
    audit_hosts(root, yasm, glslc, ndk_major)
    layout = {'host': 'linux-aarch64', 'aliases': ['linux-arm64', 'linux-x86_64'],
              'lld': (root / 'toolchains/llvm/prebuilt/linux-aarch64/bin/ld.lld').is_file(),
              'binutils': [p.relative_to(root).as_posix()[:-2] for p in sorted(root.glob('toolchains/*/prebuilt/linux-aarch64/bin/*-as'))
                           if p.name[:-3] in TRIPLES],
              'sysroots': [p for p in ('sysroot', 'platforms', 'toolchains/llvm/prebuilt/linux-aarch64/sysroot')
                           if (root / p).is_dir()]}
    (root / 'aide-package.json').write_text(json.dumps(dict(tag=tag, version=pkg_version, omitted=omitted,
                                                           layout=layout), indent=2, sort_keys=True) + '\n')
    asset = f'ndk-{tag}-aarch64-linux-android.tar.xz'
    output = Path(output)
    facts = create(root, output, top)
    if facts['size'] >= 2 * 1024**3:
        raise ValueError('package exceeds GitHub asset size limit')
    meta = {
        'tag': tag, 'kind': 'ndk', 'version': pkg_version, 'label': f'NDK {tag}',
        'asset': asset, 'archiveRoot': top, 'minApi': 28,
        'hostArch': arch, 'directOfficialArm64': arch == 'arm64',
        'omitted': omitted, 'layout': layout,
        'prerelease': item['prerelease'], 'upstream': {
            'url': item[arch]['url'], 'sha1': item[arch]['sha1'], 'size': item[arch]['size']},
        'source': f"Google Android NDK {tag}; official {arch} archive SHA-1 verified",
        'build': {'packager': os.environ.get('GITHUB_SHA') or subprocess.check_output(
            ['git', 'rev-parse', 'HEAD'], text=True).strip(),
                  'date': os.environ.get('BUILD_DATE', date.today().isoformat())},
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
