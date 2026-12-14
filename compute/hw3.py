import hashlib
import io
import json
import os
from pathlib import Path
import re


FIELDS = ('vacancy_id', 'name', 'role', 'area', 'salary_from', 'salary_to',
          'currency', 'gross', 'key_skills')
STRIP = ' \t\r\n'


def s3_client():
    import boto3
    from botocore.config import Config
    credentials_path = os.environ.get('LAB_CREDENTIALS_FILE')
    credentials = json.loads(Path(credentials_path).read_text()) if credentials_path else {}
    return boto3.client(
        's3', endpoint_url=os.environ.get('LAB_S3_ENDPOINT', 'http://127.0.0.1:9000'),
        aws_access_key_id=os.environ.get('AWS_ACCESS_KEY_ID', credentials.get('access_key')),
        aws_secret_access_key=os.environ.get('AWS_SECRET_ACCESS_KEY', credentials.get('secret_key')),
        region_name='us-east-1',
        config=Config(signature_version='s3v4', s3={'addressing_style': 'path'},
                      retries={'total_max_attempts': 2}, max_pool_connections=12,
                      request_checksum_calculation='when_required',
                      response_checksum_validation='when_required'),
    )


class StreamingReader(io.RawIOBase):
    def __init__(self, body):
        self.body = body
        self.byte_count = 0
        self.digest = hashlib.sha256()

    def readable(self):
        return True

    def readinto(self, buffer):
        data = self.body.read(len(buffer))
        buffer[:len(data)] = data
        self.byte_count += len(data)
        self.digest.update(data)
        return len(data)

    def close(self):
        self.body.close()
        super().close()


def parse_skills(value):
    return tuple(sorted({skill.strip(STRIP).lower() for skill in value.split(';')
                         if skill.strip(STRIP)}))


def salary_twice(row):
    if row['currency'] != 'RUR' or row['gross'].lower() != 'false':
        return None
    values = []
    for name in ('salary_from', 'salary_to'):
        text = row[name].strip(STRIP)
        if re.fullmatch(r'[0-9]+(?:\.0+)?', text):
            value = int(text.split('.')[0])
            if value > 0:
                values.append(value)
    if len(values) == 2:
        return sum(values)
    return 2 * values[0] if values else None


def selected(row, config):
    title_ok = bool(re.search(config['title_regex'], row['name'], re.IGNORECASE))
    skills_ok = bool(set(config.get('skill_any', ())) & set(parse_skills(row['key_skills'])))
    roles = config.get('roles')
    return (title_ok or skills_ok) and (not roles or row['role'] in roles)
