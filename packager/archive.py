"""Create deterministic single-root NDK archives."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import tarfile

EPOCH = 946684800


def create(source, output, root_name):
    source = Path(source).resolve()
    output = Path(output).resolve()
    if not source.is_dir() or not root_name or '/' in root_name or '\\' in root_name:
        raise ValueError('source must be a directory and root_name a single path component')
    expanded = 0
    output.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(output, 'w:xz', format=tarfile.PAX_FORMAT, preset=6) as archive:
        for path in sorted(source.rglob('*'), key=lambda p: p.relative_to(source).as_posix()):
            rel = path.relative_to(source).as_posix()
            info = archive.gettarinfo(str(path), arcname=f'{root_name}/{rel}')
            info.uid = info.gid = 0
            info.uname = info.gname = ''
            info.mtime = EPOCH
            if info.isdir():
                info.mode = 0o755
            elif info.issym() or info.islnk():
                info.mode = 0o777
            elif info.isfile():
                info.mode = 0o755 if path.stat().st_mode & 0o111 else 0o644
                expanded += info.size
            else:
                raise ValueError(f'unsupported filesystem entry: {path}')
            with path.open('rb') if info.isfile() else _empty() as stream:
                archive.addfile(info, stream if info.isfile() else None)
    digest = hashlib.sha256()
    with output.open('rb') as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return {'sha256': digest.hexdigest(), 'size': output.stat().st_size,
            'expandedSize': expanded, 'archiveRoot': root_name}


class _empty:
    def __enter__(self):
        return None

    def __exit__(self, *_):
        return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('source')
    parser.add_argument('output')
    parser.add_argument('archive_root')
    args = parser.parse_args()
    print(json.dumps(create(args.source, args.output, args.archive_root), sort_keys=True))


if __name__ == '__main__':
    main()
