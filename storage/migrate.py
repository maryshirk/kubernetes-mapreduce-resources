import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import boto3
from boto3.s3.transfer import TransferConfig
from botocore.config import Config
from botocore.exceptions import ClientError


HW2_BUCKET = "it-vacancies"
CALC_BUCKET = "hh-lake"
CSV = "it_vacancies_2024.csv"
RAW = f"raw/{CSV}"
CSV_SHA256 = "303db922b541e4440906f5a7e8be32fb55e8808f950ffddb8c272f1548212a65"
TRANSFER = TransferConfig(multipart_threshold=16 * 1024**2, multipart_chunksize=16 * 1024**2,
                          max_concurrency=3)


def client(endpoint, creds):
    data = json.loads(creds.read_text())
    return boto3.client("s3", endpoint_url=endpoint, region_name="us-east-1",
                        aws_access_key_id=data["access_key"], aws_secret_access_key=data["secret_key"],
                        config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                                      read_timeout=300, connect_timeout=15, max_pool_connections=8,
                                      request_checksum_calculation="when_required",
                                      response_checksum_validation="when_required"))


def digest(stream, sink=None):
    checksum = hashlib.sha256()
    length = 0
    for data in iter(lambda: stream.read(1024**2), b""):
        length += len(data)
        checksum.update(data)
        if sink is not None:
            sink.write(data)
    return length, checksum.hexdigest()


def fetch_digest(s3, bucket, key):
    with closing(s3.get_object(Bucket=bucket, Key=key)["Body"]) as stream:
        return digest(stream)


def ensure(s3, bucket):
    try:
        s3.head_bucket(Bucket=bucket)
    except ClientError as error:
        if error.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
            raise
        s3.create_bucket(Bucket=bucket)


def describe(bucket, key, fingerprint, **metadata):
    length, checksum = fingerprint
    return dict(bucket=bucket, key=key, bytes=length, sha256=checksum, **metadata)


def stage_shards(dest, manifest_path, manifest):
    parts = []
    for item in manifest["parts"]:
        key = item["key"]
        if key != f'parts/part-{item["index"]}.csv':
            raise ValueError("Unexpected shard key")
        path = manifest_path.parent / Path(key).name
        with path.open("rb") as stream:
            fp = digest(stream)
        if fp != (item["bytes"], item["sha256"]):
            raise ValueError("Local shard differs from its manifest")
        dest.upload_file(str(path), CALC_BUCKET, key, Config=TRANSFER)
        if fetch_digest(dest, CALC_BUCKET, key) != fp:
            raise ValueError("Uploaded shard differs from its manifest")
        result = describe(CALC_BUCKET, key, fp, rows=item["rows"], index=item["index"])
        print(json.dumps(result), flush=True)
        parts.append(result)
    data = manifest_path.read_bytes()
    dest.put_object(Bucket=CALC_BUCKET, Key="parts/manifest.json", Body=data, ContentType="application/json")
    fp = len(data), hashlib.sha256(data).hexdigest()
    if fetch_digest(dest, CALC_BUCKET, "parts/manifest.json") != fp:
        raise ValueError("Uploaded manifest differs from the original")
    return parts, describe(CALC_BUCKET, "parts/manifest.json", fp)


def migrate(args):
    source = client(args.source_endpoint, args.source_credentials)
    dest = client(args.dest_endpoint, args.dest_credentials)
    for bucket in (HW2_BUCKET, CALC_BUCKET):
        ensure(dest, bucket)
    manifest_path = args.parts / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    if manifest["source_sha256"] != CSV_SHA256 or manifest["source_rows"] != 229388:
        raise ValueError("Shard manifest does not correspond to the HW2 input")
    if [p["index"] for p in manifest["parts"]] != list(range(4)) or sum(
        p["rows"] for p in manifest["parts"]
    ) != manifest["source_rows"]:
        raise ValueError("Shard manifest has the wrong coverage")

    with TemporaryDirectory(dir=args.runtime) as scratch:
        data_file = Path(scratch) / CSV
        with closing(source.get_object(Bucket=HW2_BUCKET, Key=CSV)["Body"]) as stream, data_file.open("wb") as out:
            fingerprint = digest(stream, out)
        if fingerprint != (manifest["source_bytes"], CSV_SHA256):
            raise ValueError("The source S3 object does not match the HW2 digest")
        uploads = [(CALC_BUCKET, RAW), (HW2_BUCKET, CSV)]
        raw = []
        for bucket, key in uploads:
            dest.upload_file(str(data_file), bucket, key, Config=TRANSFER)
            if fetch_digest(dest, bucket, key) != fingerprint:
                raise ValueError("Downloaded CSV differs from source byte stream")
            result = describe(bucket, key, fingerprint)
            print(json.dumps(result), flush=True)
            raw.append(result)
            if bucket == CALC_BUCKET:
                parts, remote_manifest = stage_shards(dest, manifest_path, manifest)
                print(json.dumps(dict(event="CALC_INPUTS_READY", csv=result, manifest=remote_manifest)), flush=True)

    json_objects = [row for page in source.get_paginator("list_objects_v2").paginate(Bucket=HW2_BUCKET, Prefix="json/")
                    for row in page.get("Contents", []) if row["Key"].endswith(".json")]
    if len(json_objects) != 1000:
        raise ValueError("Expected the 1,000 selected JSON objects from HW2")

    def copy_json(item):
        key = item["Key"]
        with closing(source.get_object(Bucket=HW2_BUCKET, Key=key)["Body"]) as stream:
            data = stream.read()
        dest.upload_fileobj(io.BytesIO(data), HW2_BUCKET, key)
        fp = len(data), hashlib.sha256(data).hexdigest()
        if fp[0] != item["Size"] or fetch_digest(dest, HW2_BUCKET, key) != fp:
            raise ValueError("JSON copy did not pass byte verification")
        return key, fp

    with ThreadPoolExecutor(max_workers=6) as pool:
        copies = list(pool.map(copy_json, json_objects))
    manifest_sha = hashlib.sha256(json.dumps(sorted(copies), separators=(",", ":")).encode()).hexdigest()
    json_summary = dict(bucket=HW2_BUCKET, prefix="json/", verified=len(copies),
                        payload_bytes=sum(fp[0] for _, fp in copies), key_file_checksums_sha256=manifest_sha)
    print(json.dumps(json_summary), flush=True)

    return dict(raw=raw, json=json_summary, shards=parts,
                manifest=remote_manifest, source_rows=manifest["source_rows"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-endpoint", default="http://127.0.0.1:9000")
    parser.add_argument("--dest-endpoint", default="http://127.0.0.1:19000")
    parser.add_argument("--source-credentials", type=Path, required=True)
    parser.add_argument("--dest-credentials", type=Path, required=True)
    parser.add_argument("--parts", type=Path, required=True)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.runtime.mkdir(parents=True, exist_ok=True)
    result = migrate(args)
    args.output.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
