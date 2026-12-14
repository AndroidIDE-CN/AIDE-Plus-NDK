"""Bound each release matrix and quarantine failed builds until manual retry."""
import argparse
import json
import os
from pathlib import Path

from .index import REPOSITORY, release_tags, version_key
from .upstream import ROOT, catalog

LIMIT = 3


def select(upstream, policy, published, failed, tag=''):
    if tag:
        if tag not in upstream:
            raise ValueError(f'NDK not found in Google SDK repository: {tag}')
        return [tag]
    initial = {item['tag'] for item in policy['initial']}
    candidates = (initial | (set(upstream) - set(policy['known']))) & set(upstream)
    candidates.difference_update(published, failed)

    def key(name):
        suffix = name.partition('-')[2]
        return version_key(upstream[name]['revision'] + ('-' + suffix if suffix else ''))

    return sorted(candidates, key=key, reverse=True)[:LIMIT]


def reconcile(failed, attempted, published, run_url):
    for tag in attempted:
        if tag not in published:
            failed[tag] = {'run': run_url, 'reason': 'No public release after the build; inspect the failed job before retrying.'}
    return {tag: record for tag, record in failed.items() if tag not in published}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--tag', default='')
    parser.add_argument('--record', action='store_true')
    args = parser.parse_args()
    path = ROOT / 'failed.json'
    failed = json.loads(path.read_bytes())
    published = {r['tagName'] for r in release_tags()}
    if args.record:
        attempted = json.loads(os.environ['ATTEMPTED_TAGS'])
        url = f"https://github.com/{REPOSITORY}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
        records = reconcile(failed, attempted, published, url)
        path.write_text(json.dumps(records, sort_keys=True, indent=2) + '\n')
    else:
        policy = json.loads((ROOT / 'versions.json').read_bytes())
        tags = select(catalog(), policy, published, failed, args.tag)
        print(json.dumps(tags, separators=(',', ':')))


if __name__ == '__main__':
    main()
