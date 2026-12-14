import argparse
import csv
import hashlib
import io
import json
from contextlib import ExitStack
from pathlib import Path

from hw3 import FIELDS, StreamingReader


REFERENCE_SHA256 = '303db922b541e4440906f5a7e8be32fb55e8808f950ffddb8c272f1548212a65'


def sha256(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def split(source, output, count):
    output.mkdir(parents=True, exist_ok=True)
    paths = [output / f'part-{index}.csv' for index in range(count)]
    if any(path.exists() for path in [*paths, output/'manifest.json']):
        raise FileExistsError('Use a new directory for the shards')
    csv.field_size_limit(16 * 1024**2)
    row_counts = [0] * count
    raw = StreamingReader(source.open('rb'))
    with ExitStack() as stack:
        stream = stack.enter_context(io.TextIOWrapper(io.BufferedReader(raw), encoding='utf-8-sig', newline=''))
        reader = csv.DictReader(stream)
        if not set(FIELDS) <= set(reader.fieldnames or []):
            raise ValueError('Required vacancy columns are missing')
        writers = [csv.DictWriter(stack.enter_context(path.open('x', encoding='utf-8', newline='')), FIELDS,
                                  lineterminator='\r\n', extrasaction='ignore') for path in paths]
        for writer in writers:
            writer.writeheader()
        for row_number, row in enumerate(reader):
            index = row_number % count
            writers[index].writerow(row)
            row_counts[index] += 1
    if raw.digest.hexdigest() != REFERENCE_SHA256 or sum(row_counts) != 229388:
        raise ValueError('Source is not the CSV used in homework 3')
    manifest = {'source_sha256': REFERENCE_SHA256, 'source_bytes': raw.byte_count, 'source_rows': sum(row_counts),
                'parts': [{'index': index, 'key': f'parts/{path.name}', 'rows': row_counts[index],
                           'bytes': path.stat().st_size, 'sha256': sha256(path)} for index, path in enumerate(paths)]}
    (output/'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+'\n')
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('source', type=Path)
    cli.add_argument('output', type=Path)
    cli.add_argument('--parts', type=int, default=4, choices=range(1, 21), metavar='1–20')
    args = cli.parse_args()
    split(args.source, args.output, args.parts)
