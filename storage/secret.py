import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess


parser = argparse.ArgumentParser()
parser.add_argument("--credentials", type=Path, required=True)
parser.add_argument("--kubectl", default="kubectl")
parser.add_argument("--context", required=True)
args = parser.parse_args()
if not args.credentials.exists():
    data = {"access_key": "lab-" + secrets.token_hex(8), "secret_key": secrets.token_urlsafe(32)}
    fd = os.open(args.credentials, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as stream:
        json.dump(data, stream)
else:
    data = json.loads(args.credentials.read_text())
if any("\n" in data[field] or "\r" in data[field] for field in ("access_key", "secret_key")):
    raise SystemExit("Credentials must be single-line")
env = f'AWS_ACCESS_KEY_ID={data["access_key"]}\nAWS_SECRET_ACCESS_KEY={data["secret_key"]}\n'
kube = [args.kubectl, "--context", args.context]
manifest = subprocess.run(kube + ["-n", "lab-data", "create", "secret", "generic", "rustfs-credentials",
                          "--from-env-file=/dev/stdin", "--dry-run=client", "-o", "yaml"], input=env,
                          capture_output=True, text=True, check=True).stdout
subprocess.run(kube + ["-n", "lab-data", "apply", "-f", "-"], input=manifest, text=True, check=True)
