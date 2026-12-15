"""Capture the first build error, and synchronize one issue per held NDK."""
import json
import re
import subprocess

from .index import REPOSITORY, gh_json
from .upstream import ROOT, TAG

LABEL = 'build-failure'
TITLE = '[build-failure] NDK '


def diagnostic(log):
    for line in log.splitlines():
        text = re.sub(r'\x1b\[[0-9;]*m|^\S+Z\s+', '', line).strip()
        if re.search(r'\b(?:\w*Error|error|ERROR|fatal):|CMake Error|undefined reference|ninja: error|cp: cannot stat|Unrecognized upstream ld|##\[error\]', text):
            return text.replace('##[error]', '')[:400]
    return ''


def reasons(run, tags):
    result = {}
    if not tags:
        return result
    try:
        pages = gh_json('api', '--paginate', '--slurp',
                        f'repos/{REPOSITORY}/actions/runs/{run}/jobs?per_page=100')
        for job in (job for page in pages for job in page['jobs']):
            if job['conclusion'] not in ('failure', 'cancelled', 'timed_out'):
                continue
            for tag in tags:
                if tag in result or f'({tag})' not in job['name'] or job['name'].endswith('/ required'):
                    continue
                step = next((s['name'] for s in job['steps'] if s['conclusion'] == 'failure'), job['conclusion'])
                result[tag] = f"{job['name']}: {step}"
                log = subprocess.run(['gh', 'api', '--allow-escape-sequences',
                                      f"repos/{REPOSITORY}/actions/jobs/{job['id']}/logs"],
                                     capture_output=True, timeout=90)
                error = diagnostic(log.stdout.decode(errors='replace'))
                if error:
                    result[tag] = f"{job['name']}: {error}"
    except (subprocess.SubprocessError, ValueError) as error:
        print(f'::warning::Could not read all job logs: {error}')
    return result


def gh(*args):
    subprocess.run(['gh', *args, '--repo', REPOSITORY], check=True)


def sync(failed, published):
    issues = gh_json('issue', 'list', '--repo', REPOSITORY, '--label', LABEL, '--state', 'all',
                     '--limit', '1000', '--json', 'number,title,state,body,comments')
    existing = {i['title'][len(TITLE):]: i for i in issues if i['title'].startswith(TITLE)}
    for tag in published & existing.keys():
        if existing[tag]['state'] == 'OPEN':
            gh('issue', 'close', str(existing[tag]['number']), '--comment',
               f'https://github.com/{REPOSITORY}/releases/tag/{tag}')
    for tag, record in failed.items():
        if tag in published or record.get('status') != 'manual' or not re.fullmatch(TAG, tag):
            continue
        body = f"{record['run']}\n\n    {record['reason'].replace(chr(10), ' ')}\n\n`gh workflow run release.yml -f tag={tag}`"
        issue = existing.get(tag)
        if not issue:
            gh('label', 'create', LABEL, '--color', 'B60205', '--force')
            gh('issue', 'create', '--title', TITLE + tag, '--label', LABEL, '--body', body)
        else:
            number = str(issue['number'])
            if issue['state'] != 'OPEN':
                gh('issue', 'reopen', number)
            if not any(record['run'] in item['body'] for item in [issue, *issue['comments']]):
                gh('issue', 'comment', number, '--body', body)


if __name__ == '__main__':
    sync(json.loads((ROOT / 'failed.json').read_bytes()),
         {r['id'][4:] for r in json.loads((ROOT / 'index.json').read_bytes())['packages']})
