"""Compute daily NDK coverage from the SDK and AGP, and record failed attempts."""
import argparse
from datetime import datetime, timedelta, timezone
import json
import os
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET

from .index import REPOSITORY, release_tags, version_key
from .upstream import ROOT, TAG, catalog

LIMIT = 3
MAX_ATTEMPTS = 4  # first build and three automatic retries
MAVEN = 'https://dl.google.com/dl/android/maven2/com/android/tools/build/gradle/maven-metadata.xml'
NOTES = 'https://developer.android.com/build/releases/agp-{}-0-release-notes?hl=en'


def defaults(policy):
    # The pinned historical rows include AGP 3.6/4.0 (no compatibility table).
    result = dict(policy['agpDefaults'])
    try:
        with urllib.request.urlopen(MAVEN, timeout=30) as stream:
            releases = ET.parse(stream).findall('versioning/versions/version')
        series = {m[1] for v in releases if (m := re.fullmatch(r'(\d+\.\d+)\.\d+', v.text))}
    except (OSError, ET.ParseError) as error:
        print(f'::warning::AGP metadata unavailable: {error}', file=sys.stderr)
        return result
    for key in sorted(series - result.keys()):
        if tuple(map(int, key.split('.'))) < (3, 6):
            continue
        url = NOTES.format(key.replace('.', '-'))
        try:
            with urllib.request.urlopen(url, timeout=30) as stream:
                text = re.sub(r'<[^>]*>', ' ', stream.read().decode())
            match = re.search(r'\bNDK\s+N/A\s+(\d+\.\d+\.\d+)\b', text.replace('&nbsp;', ' '))
            if not match:
                raise ValueError('missing NDK default')
            result[key] = match[1]
            print(f'AGP {key}: {match[1]} ({url})', file=sys.stderr)
        except (OSError, ValueError) as error:
            print(f'::warning::{url}: {error}', file=sys.stderr)
    return result


def scope(upstream, agp):
    latest = {}
    previews = {}
    wanted = set()
    for name, item in upstream.items():
        match = re.fullmatch(TAG, name)
        if not match or int(match[1]) < 17:
            continue
        major = int(match[1])
        key = version_key(item['revision'] + (match[3] or ''))
        if match[3]:
            # RC supersedes beta even if the build IDs came from different branches.
            candidate = (key[-2:], key, name)
            previews[major] = max(previews.get(major, ()), candidate)
        else:
            latest[major] = max(latest.get(major, ()), (key, name))
            if item['revision'] in agp.values():
                wanted.add(name)
    wanted.update(name for _, name in latest.values())
    next_major = max(latest, default=16) + 1
    if next_major in previews:
        wanted.add(previews[next_major][-1])
    return wanted


def eligible(record, now):
    if record.get('status') in ('manual', 'skip') or record.get('attempts', 0) >= MAX_ATTEMPTS:
        return False
    last = record.get('lastAttempt')
    return not last or now - datetime.fromisoformat(last) >= timedelta(days=1)


def select(upstream, policy, published, failed, tag='', now=None):
    if tag:
        if tag not in upstream:
            raise ValueError(f'NDK not found in Google SDK repository: {tag}')
        return [tag]
    now = now or datetime.now(timezone.utc)
    wanted = scope(upstream, policy['agpDefaults']) - set(published)
    pending = [name for name in wanted if eligible(failed.get(name, {}), now)]
    return sorted(pending, key=lambda name: version_key(upstream[name]['revision']), reverse=True)[:LIMIT]


def reconcile(failed, attempted, published, run_url, reasons=None, now=None):
    now = now or datetime.now(timezone.utc)
    records = {k: v for k, v in failed.items() if k not in published}
    for tag in attempted:
        if tag in published:
            continue
        old = records.get(tag, {})
        if old.get('run') == run_url:
            continue
        attempts = old.get('attempts', 0) + 1
        records[tag] = dict(run=run_url, attempts=attempts, lastAttempt=now.isoformat(timespec='seconds'),
                            status='manual' if attempts >= MAX_ATTEMPTS else 'retry',
                            reason=(reasons or {}).get(tag, 'Publication did not produce a public Release'))
    return records


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--tag', default='')
    parser.add_argument('--record', action='store_true')
    args = parser.parse_args()
    path = ROOT / 'failed.json'
    failed = json.loads(path.read_bytes())
    published = {r['tagName'] for r in release_tags()}
    if args.record:
        from .failures import reasons
        attempted = json.loads(os.environ['ATTEMPTED_TAGS'])
        run = os.environ['GITHUB_RUN_ID']
        url = f"https://github.com/{REPOSITORY}/actions/runs/{run}/attempts/{os.environ['GITHUB_RUN_ATTEMPT']}"
        records = reconcile(failed, attempted, published, url, reasons(run, set(attempted) - published))
        path.write_text(json.dumps(records, sort_keys=True, indent=2) + '\n')
    else:
        policy = json.loads((ROOT / 'versions.json').read_bytes())
        if not args.tag:
            policy['agpDefaults'] = defaults(policy)
        upstream = catalog()
        tags = select(upstream, policy, published, failed, args.tag)
        if os.environ.get('GITHUB_OUTPUT'):
            custom = [t for t in tags if not args.tag and failed.get(t, {}).get('attempts') and 'x86_64' in upstream[t]]
            with open(os.environ['GITHUB_OUTPUT'], 'a') as out:
                print('custom=' + json.dumps(custom), file=out)
        print(json.dumps(tags, separators=(',', ':')))


if __name__ == '__main__':
    main()
