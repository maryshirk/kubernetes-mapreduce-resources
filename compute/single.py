import argparse
import json
import os
from pathlib import Path
from string import Template
import subprocess
import time


HERE = Path(__file__).resolve().parent
NAMESPACE = 'lab-data'
MIB = 1024**2


def kubectl(*args, **kwargs):
    return subprocess.run([os.environ.get('KUBECTL', 'kubectl'), '-n', NAMESPACE, *args],
                          text=True, capture_output=True, **kwargs)


def collect(directory, name, args):
    result = kubectl(*args)
    (directory/name).write_text(result.stdout+result.stderr)
    return result


def run_job(output, name, path, request, limit, expected, resume=False):
    directory = output/name
    directory.mkdir(exist_ok=resume)
    summary_path = directory/'summary.json'
    if resume and summary_path.is_file():
        summary = json.loads(summary_path.read_text())
        if (summary['request'], summary['limit'], summary['terminated']['reason']) != (request, limit, expected):
            raise RuntimeError(f'{name} has a different saved result')
        return summary
    values = {'JOB_NAME': name, 'CSV_HOST_PATH': path, 'MEM_REQUEST': request, 'MEM_LIMIT': limit}
    text = Template((HERE/'manifests/single-job.yaml.in').read_text()).substitute(values)
    (directory/'job.yaml').write_text(text.replace(path, '${CSV_HOST_PATH}'))
    existing = kubectl('get', 'job', name, '-o', 'json', '--ignore-not-found', check=True) if resume else None
    if existing is not None and existing.stdout.strip():
        spec = json.loads(existing.stdout)['spec']['template']['spec']
        resources = spec['containers'][0]['resources']
        if resources['requests']['memory'] != request or resources['limits']['memory'] != limit:
            raise RuntimeError(f'{name} already exists with different resources')
        print(f'Collecting existing job/{name}', flush=True)
    else:
        launched = kubectl('create', '-f', '-', input=text, check=True)
        print(launched.stdout.strip(), flush=True)
    deadline = time.monotonic() + 260
    while time.monotonic() < deadline:
        response = kubectl('get', 'pods', '-l', f'job-name={name}', '-o', 'json', '--request-timeout=5s')
        if response.returncode != 0:
            print(response.stderr.strip(), flush=True)
            time.sleep(1)
            continue
        pod = next(iter(json.loads(response.stdout)['items']), {})
        statuses = pod.get('status', {}).get('containerStatuses', [])
        ended = statuses[0]['state'].get('terminated', {}) if statuses else {}
        if ended:
            break
        time.sleep(0.5)
    else:
        raise TimeoutError(f'{name} did not terminate')
    pod_name = pod['metadata']['name']
    collect(directory, 'get.txt', ('get', 'pod', pod_name, '-o', 'wide'))
    description = collect(directory, 'describe.txt', ('describe', 'pod', pod_name))
    (directory/'describe.txt').write_text((description.stdout+description.stderr).replace(path, '${CSV_HOST_PATH}'))
    collect(directory, 'job.txt', ('describe', 'job', name))
    (directory/'job.txt').write_text((directory/'job.txt').read_text().replace(path, '${CSV_HOST_PATH}'))
    pod_log = collect(directory, 'pod.log', ('logs', pod_name))
    result = dict(name=name, pod=pod_name, request=request, limit=limit, terminated=ended)
    if ended['reason'] != expected:
        raise RuntimeError(f'{name} terminated with {ended}, expected {expected}')
    for line in pod_log.stdout.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get('event') == 'result':
            result.update(result=row)
    if expected == 'Completed':
        memory = result['result']['memory']
        if (not result['result']['matches_hw3'] or not memory['cgroup_peak_bytes']
                or memory['cgroup_limit_bytes'] != int(limit.removesuffix('Mi'))*MIB):
            raise RuntimeError(f'{name} has no verified result or effective cgroup limit')
    summary_path.write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--csv-host-path', required=True)
    parser.add_argument('--logs', required=True, type=Path)
    parser.add_argument('--resume', action='store_true')
    args = parser.parse_args()
    args.logs.mkdir(parents=True, exist_ok=True)
    failed = run_job(args.logs, 'pairs-oom', args.csv_host_path, '16Mi', '20Mi', 'OOMKilled', args.resume)
    measured = run_job(args.logs, 'pairs-measure', args.csv_host_path, '64Mi', '1536Mi', 'Completed', args.resume)
    peak = measured['result']['memory']['cgroup_peak_bytes']
    if peak >= measured['result']['memory']['cgroup_limit_bytes']:
        raise RuntimeError('Measurement reached the safety limit; run with a larger measuring budget')
    target = max((peak * 5 + 3)//4, peak+16*MIB)
    limit = (target+16*MIB-1)//(16*MIB)*16
    chosen = run_job(args.logs, 'pairs-tuned', args.csv_host_path, '64Mi', f'{limit}Mi', 'Completed', args.resume)
    summary = {'plan': 'max(1.25*peak, peak+16MiB), rounded up to 16MiB', 'measured_peak_bytes': peak,
               'chosen_limit_mib': limit, 'jobs': [failed, measured, chosen]}
    (args.logs/'single-summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2)+'\n')
    print(f'Observed cgroup peak {peak} bytes, chose {limit}Mi', flush=True)


if __name__ == '__main__':
    main()
