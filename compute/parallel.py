import argparse
import json
from pathlib import Path
import re

from single import collect, kubectl


HERE = Path(__file__).resolve().parent


def run_job(output, stage, run_id):
    name = f'pairs-{stage}'
    command = HERE/'manifests'/f'{stage}.yaml'
    manifest = command.read_text().replace('"lab-final"', f'"{run_id}"')
    result = kubectl('create', '-f', '-', input=manifest, check=True)
    (output/f'{stage}-job.yaml').write_text(manifest)
    (output/f'{stage}-create.txt').write_text(result.stdout)
    completion = collect(output, f'{stage}-wait.txt', ('wait', '--for=condition=complete', f'job/{name}', '--timeout=240s'))
    collect(output, f'{stage}-describe.txt', ('describe', 'job', name))
    collect(output, f'{stage}-pods.txt', ('get', 'pods', '-l', f'job-name={name}', '-o', 'wide'))
    pods = kubectl('get', 'pods', '-l', f'job-name={name}', '-o', 'json', check=True)
    completed = []
    for pod in json.loads(pods.stdout)['items']:
        pod_name = pod['metadata']['name']
        pod_log = collect(output, f'{pod_name}.log', ('logs', '--timestamps', pod_name))
        if pod['status']['phase'] == 'Succeeded':
            event = next(json.loads(line.split(' ', 1)[1]) for line in pod_log.stdout.splitlines() if '"event":"result"' in line)
            container = pod['status']['containerStatuses'][0]['state']['terminated']
            event.update(pod=pod_name, started_at=container['startedAt'], finished_at=container['finishedAt'])
            completed.append(event)
    completion.check_returncode()
    return completed


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--logs', required=True, type=Path)
    parser.add_argument('--run-id', required=True)
    args = parser.parse_args()
    if not re.fullmatch('[a-z0-9][a-z0-9-]{0,62}', args.run_id):
        parser.error('Invalid run identifier')
    args.logs.mkdir(parents=True, exist_ok=True)
    maps = sorted(run_job(args.logs, 'map', args.run_id), key=lambda event: event['index'])
    if [part['index'] for part in maps] != [0, 1, 2, 3]:
        raise RuntimeError('Expected each of the four map indexes exactly once')
    reduce, = run_job(args.logs, 'reduce', args.run_id)
    assert reduce['matches_hw3']
    (args.logs/'parallel-summary.json').write_text(json.dumps({'run_id': args.run_id, 'map': maps, 'reduce': reduce},
                                                            ensure_ascii=False, indent=2)+'\n')
    print(f'Reduced {len(maps)} partials, {reduce["pairs"]} pairs, SHA-256 {reduce["canonical_sha256"]}', flush=True)


if __name__ == '__main__':
    main()
