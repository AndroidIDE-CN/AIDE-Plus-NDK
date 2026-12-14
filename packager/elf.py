"""Audit Android aarch64 ELF host tools with readelf output."""
import argparse
import os
from pathlib import Path
import re
import subprocess

ALLOWED_NEEDED = frozenset({
    'libc.so', 'libm.so', 'libdl.so', 'liblog.so', 'libz.so', 'libandroid.so',
    'libjnigraphics.so', 'libc++_shared.so', 'libunwind.so',
})


def audit_output(path, output, min_api=28):
    if not re.search(r'Class:\s*ELF64\b', output) or not re.search(r'Machine:\s*AArch64\b', output):
        raise ValueError(f'{path}: expected 64-bit AArch64 ELF')
    kind = re.search(r'Type:\s*(\S+)', output)
    if not kind or kind.group(1) not in ('DYN', 'DYN (Shared object file)'):
        raise ValueError(f'{path}: expected ET_DYN PIE or shared object')
    interp = re.search(r'Requesting program interpreter:\s*([^\]]+)', output)
    if interp and interp.group(1).strip() != '/system/bin/linker64':
        raise ValueError(f'{path}: unexpected PT_INTERP {interp.group(1).strip()}')
    if not interp and not str(path).endswith('.so'):
        raise ValueError(f'{path}: executable is missing PT_INTERP (static or non-PIE ELF)')
    if 'DYNAMIC' not in output:
        raise ValueError(f'{path}: missing PT_DYNAMIC')
    needed = set(re.findall(r'\(NEEDED\).*?Shared library: \[([^]]+)\]', output))
    unexpected = sorted(needed - ALLOWED_NEEDED)
    if unexpected:
        raise ValueError(f'{path}: disallowed DT_NEEDED: {", ".join(unexpected)}')
    api = re.search(r'\bAPI:\s*(\d+)\b', output)
    if api and int(api.group(1)) > min_api:
        raise ValueError(f'{path}: Android API {api.group(1)} exceeds minApi {min_api}')
    if interp and not api:
        raise ValueError(f'{path}: missing Android API note')
    return {'path': str(path), 'needed': sorted(needed), 'api': int(api.group(1)) if api else None,
            'type': kind.group(1), 'interpreter': interp.group(1).strip() if interp else None}


def audit_file(path, readelf='llvm-readelf', min_api=28):
    path = Path(path)
    with path.open('rb') as stream:
        if stream.read(4) != b'\x7fELF':
            return None
    result = subprocess.run([readelf, '-h', '-l', '-d', '-n', str(path)], check=True,
                            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return audit_output(path, result.stdout, min_api)


def audit_tree(root, readelf='llvm-readelf', min_api=28):
    results = []
    for path in sorted(Path(root).rglob('*')):
        if not path.is_file() or path.is_symlink():
            continue
        executable = bool(path.stat().st_mode & 0o111)
        shared = path.name.endswith('.so') or '.so.' in path.name
        if executable or shared:
            result = audit_file(path, readelf, min_api)
            if result:
                results.append(result)
    if not results:
        raise ValueError(f'no ELF executables or shared libraries found: {root}')
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('root')
    parser.add_argument('--readelf', default='llvm-readelf')
    parser.add_argument('--min-api', type=int, default=28)
    args = parser.parse_args()
    for result in audit_tree(args.root, args.readelf, args.min_api):
        print(result['path'])


if __name__ == '__main__':
    main()
