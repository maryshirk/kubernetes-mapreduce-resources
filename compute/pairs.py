import argparse
from collections import defaultdict
from contextlib import contextmanager
import csv
import gzip
import hashlib
import io
from itertools import combinations
import json
import os
from pathlib import Path
import resource
import statistics
import sys
import time

from hw3 import FIELDS, StreamingReader, parse_skills, s3_client, salary_twice, selected


DIRECTORY = Path(__file__).parent
CONFIG = json.loads((DIRECTORY/'config.json').read_text())
REFERENCE = json.loads((DIRECTORY/'reference.json').read_text())
BUCKET = CONFIG['bucket']
FIELDS_OUTPUT = ('region', 'skills', 'frequency', 'salary_count', 'median_salary_rub')


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()


def emit(event, **details):
    print(encode({'event': event, **details}).decode(), flush=True)


def read_int(path):
    try:
        value = path.read_text().strip()
        return int(value) if value != 'max' else None
    except (OSError, ValueError):
        return None


def memory():
    info = {'process_peak_bytes': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss *
            (1024 if sys.platform == 'linux' else 1)}
    if sys.platform == 'linux':
        root = Path('/sys/fs/cgroup')
        limit = 'memory.max'
        peak = 'memory.peak'
        if not (root/limit).exists() and (root/'memory').is_dir():
            root = root/'memory'
            limit, peak = 'memory.limit_in_bytes', 'memory.max_usage_in_bytes'
        name = next((line.split(':', 2)[2] for line in Path('/proc/self/cgroup').read_text().splitlines()
                     if line.startswith('0::') or ':memory:' in line), '/')
        directory = root/name.lstrip('/')
        if not (directory/limit).exists():
            directory = root
        info.update(cgroup_peak_bytes=read_int(directory/peak),
                    cgroup_limit_bytes=read_int(directory/limit),
                    cgroup_peak_file=str(directory/peak))
    return info


def new_pairs():
    return defaultdict(lambda: [0, []])


@contextmanager
def records(body):
    csv.field_size_limit(16 * 1024**2)
    raw = StreamingReader(body)
    with io.TextIOWrapper(io.BufferedReader(raw, 1024 * 1024), encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        if not set(FIELDS) <= set(reader.fieldnames or []):
            raise ValueError('Required vacancy columns are missing')
        yield reader, raw


def calculate(body):
    groups = new_pairs()
    with records(body) as (reader, raw):
        rows = matched = 0
        for row in reader:
            rows += 1
            if not selected(row, CONFIG):
                continue
            matched += 1
            salary = salary_twice(row)
            for pair in combinations(parse_skills(row['key_skills']), 2):
                count, samples = groups[pair]
                groups[pair][0] = count + 1
                if salary is not None:
                    samples.append(salary)
    return groups, dict(rows=rows, matched=matched, sha256=raw.digest.hexdigest(), bytes=raw.byte_count)


def verify(groups, rows, matched):
    rows_out = [['__ALL__', list(pair), frequency, len(salaries),
                 statistics.median(salaries)/2 if salaries else None]
                for pair, (frequency, salaries) in sorted(groups.items())]
    digest = hashlib.sha256(encode(rows_out)).hexdigest()
    top10 = [dict(zip(FIELDS_OUTPUT, item)) for item in sorted(rows_out, key=lambda item: (-item[2], item[1]))[:10]]
    answer = dict(rows=rows, matched=matched, pairs=len(rows_out), occurrences=sum(row[2] for row in rows_out),
                  canonical_sha256=digest, top10=top10)
    if (rows, matched) != (229388, 7993) or any(answer[key] != REFERENCE[key] for key in REFERENCE):
        raise ValueError('Full pair digest or top 10 differs from homework 3')
    answer['matches_hw3'] = True
    return answer


def get_bytes(client, key):
    with client.get_object(Bucket=BUCKET, Key=key)['Body'] as body:
        return body.read()


def read_manifest(client):
    raw = get_bytes(client, 'parts/manifest.json')
    manifest = json.loads(raw)
    if manifest['source_sha256'] != '303db922b541e4440906f5a7e8be32fb55e8808f950ffddb8c272f1548212a65':
        raise ValueError('Unexpected original CSV hash')
    if [part['index'] for part in manifest['parts']] != list(range(len(manifest['parts']))):
        raise ValueError('Unexpected shard indexes')
    return manifest, hashlib.sha256(raw).hexdigest()


def partial_key(run_id, index):
    return f'results/{run_id}/partial-{index}.json.gz'


def map_part(client, run_id, index):
    manifest, manifest_sha256 = read_manifest(client)
    if not 0 <= index < len(manifest['parts']):
        raise ValueError('Job index outside shard manifest')
    part = manifest['parts'][index]
    groups, stats = calculate(client.get_object(Bucket=BUCKET, Key=part['key'])['Body'])
    if any(stats[field] != part[field] for field in ('rows', 'bytes', 'sha256')):
        raise ValueError(f'Shard {index} failed integrity checks')
    records_out = [[pair, frequency, samples] for pair, (frequency, samples) in sorted(groups.items())]
    payload = gzip.compress(encode(dict(index=index, manifest_sha256=manifest_sha256, stats=stats,
                                       records=records_out)), mtime=0)
    key = partial_key(run_id, index)
    client.put_object(Bucket=BUCKET, Key=key, Body=payload, ContentType='application/gzip')
    return dict(index=index, input=part['key'], output=key, pairs=len(records_out), payload_bytes=len(payload), **stats)


def reduce_all(client, run_id):
    manifest, manifest_sha256 = read_manifest(client)
    groups = new_pairs()
    total_rows = total_matched = 0
    for spec in manifest['parts']:
        index = spec['index']
        blob = json.loads(gzip.decompress(get_bytes(client, partial_key(run_id, index))))
        if blob['index'] != index or blob['manifest_sha256'] != manifest_sha256:
            raise ValueError(f'Stale or mismatched map output for index {index}')
        stats = blob['stats']
        if any(stats[field] != spec[field] for field in ('rows', 'bytes', 'sha256')):
            raise ValueError(f'Map output integrity mismatch for index {index}')
        total_rows += stats['rows']
        total_matched += stats['matched']
        for pair, count, salaries in blob['records']:
            key = tuple(pair)
            groups[key][0] += count
            groups[key][1].extend(salaries)
    if total_rows != manifest['source_rows']:
        raise ValueError('Missing input records in map outputs')
    result = verify(groups, total_rows, total_matched)
    client.put_object(Bucket=BUCKET, Key=f'results/{run_id}/top10.json', Body=encode(result), ContentType='application/json')
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=('one', 'map', 'reduce'))
    parser.add_argument('--csv', type=Path)
    parser.add_argument('--run-id', default='lab-final')
    parser.add_argument('--index', type=int)
    args = parser.parse_args()
    started = time.monotonic()
    emit('start', mode=args.mode, memory=memory())
    if args.mode == 'one':
        body = args.csv.open('rb') if args.csv else s3_client().get_object(Bucket=BUCKET, Key=CONFIG['key'])['Body']
        groups, stats = calculate(body)
        if stats['sha256'] != '303db922b541e4440906f5a7e8be32fb55e8808f950ffddb8c272f1548212a65':
            raise ValueError('Input CSV differs from homework 3')
        result = verify(groups, stats['rows'], stats['matched'])
        result.update(source_sha256=stats['sha256'], source_bytes=stats['bytes'])
    elif args.mode == 'map':
        index = args.index if args.index is not None else int(os.environ['JOB_COMPLETION_INDEX'])
        result = map_part(s3_client(), args.run_id, index)
    else:
        result = reduce_all(s3_client(), args.run_id)
    emit('result', mode=args.mode, elapsed_s=round(time.monotonic()-started, 3), memory=memory(), **result)


if __name__ == '__main__':
    main()
