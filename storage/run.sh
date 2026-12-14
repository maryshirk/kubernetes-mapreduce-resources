#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 6 ]]; then
  printf 'Usage: %s <kubectl> <context> <old-credentials> <shards-dir> <runtime-dir> <logs-dir>\n' "$0" >&2
  exit 2
fi

kubectl=$1
context=$2
old_credentials=$3
parts=$4
runtime=$5
logs=$6
kube=("$kubectl" --context "$context")
python_bin=${PYTHON_BIN:-python3}
mkdir -p "$runtime" "$logs"
exec > >(tee "$logs/deploy.txt") 2>&1

printf '$ kubectl --context %s apply -f storage/rustfs.yaml\n' "$context"
"${kube[@]}" apply -f storage/rustfs.yaml
printf '$ python storage/secret.py --context %s --credentials <destination-credentials>\n' "$context"
"$python_bin" storage/secret.py --kubectl "$kubectl" --context "$context" --credentials "$runtime/credentials.json"

printf '$ kubectl -n lab-data rollout status deployment/rustfs --timeout=300s\n'
"${kube[@]}" -n lab-data rollout status deployment/rustfs --timeout=300s
printf '$ kubectl -n lab-data get deployment,pod,pvc,service -o wide\n'
"${kube[@]}" -n lab-data get deployment,pod,pvc,service -o wide
printf '$ kubectl -n lab-data get endpointslices -l kubernetes.io/service-name=rustfs -o wide\n'
"${kube[@]}" -n lab-data get endpointslices -l kubernetes.io/service-name=rustfs -o wide
"${kube[@]}" -n lab-data logs deployment/rustfs > "$logs/rustfs.txt"

printf '$ kubectl -n lab-data port-forward --address 127.0.0.1 svc/rustfs 19000:9000\n'
"${kube[@]}" -n lab-data port-forward --address 127.0.0.1 svc/rustfs 19000:9000 > "$runtime/port-forward.txt" 2>&1 &
forward_pid=$!
trap 'kill "$forward_pid" 2>/dev/null || true' EXIT
for i in {1..30}; do
  if curl --silent --fail --max-time 2 http://127.0.0.1:19000/health/ready >/dev/null; then
    break
  fi
  kill -0 "$forward_pid"
  sleep 1
done
head -n 2 "$runtime/port-forward.txt"
curl --silent --show-error --fail --max-time 2 -o /dev/null -w 'GET /health/ready: HTTP %{http_code}\n' http://127.0.0.1:19000/health/ready
if [[ -n ${MIGRATION_GATE:-} ]]; then
  for i in {1..300}; do
    [[ -e "$MIGRATION_GATE" ]] && break
    kill -0 "$forward_pid"
    sleep 1
  done
  [[ -e "$MIGRATION_GATE" ]]
fi
printf '$ python storage/migrate.py --source-credentials <old-credentials> --dest-credentials <destination-credentials> --parts <shards> --runtime <runtime> --output logs/storage/migration.json\n'
"$python_bin" -u storage/migrate.py --source-credentials "$old_credentials" --dest-credentials "$runtime/credentials.json" \
  --parts "$parts" --runtime "$runtime" --output "$logs/migration.json" | tee "$logs/copy.txt"

printf '$ kubectl -n lab-data exec deployment/rustfs -- du -sh /data/disk1 /data/disk2 /data/disk3 /data/disk4\n'
"${kube[@]}" -n lab-data exec deployment/rustfs -- du -sh /data/disk1 /data/disk2 /data/disk3 /data/disk4
