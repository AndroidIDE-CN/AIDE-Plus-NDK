"""Audit Android aarch64 ELF host tools with readelf output."""
import argparse
from functools import lru_cache
import os
from pathlib import Path
import re
import subprocess

ALLOWED_NEEDED = frozenset({
    'libc.so', 'libm.so', 'libdl.so', 'liblog.so', 'libz.so', 'libandroid.so',
    'libjnigraphics.so',
})


def audit_output(path, output, min_api=28, bundled=()):
    if not re.search(r'Class:\s*ELF64\b', output) or not re.search(r'Machine:\s*AArch64\b', output):
        raise ValueError(f'{path}: expected 64-bit AArch64 ELF')
    kind = re.search(r'Type:\s*(\S+)', output)
    if not kind or kind.group(1) != 'DYN':
        raise ValueError(f'{path}: expected ET_DYN PIE or shared object')
    interp = re.search(r'Requesting program interpreter:\s*([^\]]+)', output)
    if interp and interp.group(1).strip() != '/system/bin/linker64':
        raise ValueError(f'{path}: unexpected PT_INTERP {interp.group(1).strip()}')
    if not interp and not re.search(r'\.so(?:\.\d+)*$', str(path)):
        raise ValueError(f'{path}: executable is missing PT_INTERP (static or non-PIE ELF)')
    if 'DYNAMIC' not in output:
        raise ValueError(f'{path}: missing PT_DYNAMIC')
    needed = set(re.findall(r'\(NEEDED\).*?Shared library: \[([^]]+)\]', output))
    if 'libc.so' not in needed:
        raise ValueError(f'{path}: missing bionic libc')
    if interp and not re.search(r'\bPIE\b|Position-Independent Executable', output):
        raise ValueError(f'{path}: missing PIE flag')
    unexpected = sorted(needed - ALLOWED_NEEDED - set(bundled))
    if unexpected:
        raise ValueError(f'{path}: disallowed DT_NEEDED: {", ".join(unexpected)}')
    if needed.intersection(bundled) and not re.search(r'\(RUNPATH\).*?\[\$ORIGIN/\.\./lib\]', output):
        raise ValueError(f'{path}: missing bundle-relative RUNPATH')
    decoded = re.search(r'\bAPI(?: level)?:\s*(\d+)\b', output)
    raw = re.search(r'\bAndroid\s+0x[\da-fA-F]+\s+NT_VERSION[^\n]*\s+description data:\s*((?:[\da-fA-F]{2}\s+){3}[\da-fA-F]{2})\b', output)
    api = int(decoded[1]) if decoded else int.from_bytes(bytes.fromhex(raw[1]), 'little') if raw else None
    if api and api > min_api:
        raise ValueError(f'{path}: Android API {api} exceeds minApi {min_api}')
    if not api:
        raise ValueError(f'{path}: missing Android API note')
    return {'path': str(path), 'needed': sorted(needed), 'api': api,
            'type': kind.group(1), 'interpreter': interp.group(1).strip() if interp else None}


def symbols(output, imports, include_weak=True):
    names = set()
    for line in output.splitlines():
        fields = line.split()
        if len(fields) < 8 or not fields[0].endswith(':') or fields[4] not in ('GLOBAL', 'WEAK'):
            continue
        # Undefined weak functions are optional runtime capabilities. Bionic
        # resolves them to null when the device API does not provide them.
        if imports and not include_weak and fields[4] == 'WEAK':
            continue
        if (fields[6] == 'UND') != imports:
            continue
        name = fields[7].replace('@@', '@')
        # Clang may emit optional weak C++ TLS initializer hooks, not libc calls.
        if imports and fields[4] == 'WEAK' and name.startswith('_ZTH') and '@' not in name:
            continue
        names.add(name)
        if not imports:
            names.add(name.split('@')[0])
    return names


@lru_cache(maxsize=64)
def exports(path, readelf):
    data = subprocess.check_output([readelf, '-W', '--dyn-syms', path], text=True, env=dict(os.environ, LC_ALL='C'))
    result = symbols(data, False)
    if not result:
        raise ValueError(f'{path}: empty dynamic symbol table')
    return result


def audit_file(path, readelf='readelf', min_api=28, stubs=None, bundled=None):
    path = Path(path)
    with path.open('rb') as stream:
        if stream.read(4) != b'\x7fELF':
            return None
    bundled = bundled or {}
    output = subprocess.check_output([readelf, '-Whldn', '--dyn-syms', path], text=True,
                                     env=dict(os.environ, LC_ALL='C'))
    result = audit_output(path, output, min_api, bundled)
    if stubs is not None:
        unresolved = symbols(output, True, include_weak=False)
        for name in result['needed']:
            unresolved.difference_update(exports(bundled.get(name, stubs / name), readelf))
        if unresolved:
            raise ValueError(f'{path}: missing from API {min_api} dependencies: {sorted(unresolved)}')
    return result


def audit_tree(root, readelf='readelf', min_api=28, stubs=None, bundled=None):
    results = []
    for path in sorted(Path(root).rglob('*')):
        if not path.is_file() or path.is_symlink():
            continue
        result = audit_file(path, readelf, min_api, stubs, bundled)
        if result:
            results.append(result)
    if not results:
        raise ValueError(f'no ELF executables or shared libraries found: {root}')
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('root')
    parser.add_argument('--readelf', default='readelf')
    parser.add_argument('--stubs', type=Path)
    parser.add_argument('--min-api', type=int, default=28)
    args = parser.parse_args()
    for result in audit_tree(args.root, args.readelf, args.min_api, args.stubs):
        print(result['path'])


if __name__ == '__main__':
    main()
