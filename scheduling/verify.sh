#!/usr/bin/env bash
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
cd "$here/.."

k() {
  printf '$ kubectl'
  printf ' %q' "$@"
  printf '\n'
  kubectl "$@"
}

await_text() {
  local namespace=$1 object=$2 pattern=$3 output
  for _ in {1..100}; do
    output=$(kubectl -n "$namespace" describe "$object")
    if [[ "$output" == *"$pattern"* ]]; then
      printf '$ kubectl -n %s describe %s\n%s\n' "$namespace" "$object" "$output"
      return
    fi
    sleep 1
  done
  printf 'Missing %s in %s\n' "$pattern" "$object" >&2
  return 1
}

wait_pod() {
  local namespace=$1 name=$2 wait_for=$3 pod
  for _ in {1..100}; do
    pod=$(kubectl -n "$namespace" get pod -l "job-name=$name" -o name)
    if [[ -n "$pod" ]]; then
      k -n "$namespace" wait --for="$wait_for" "$pod" --timeout=100s
      return
    fi
    sleep 1
  done
  printf 'Missing Pod for %s/%s\n' "$namespace" "$name" >&2
  return 1
}

section=${1:-all}
if [[ "$section" != cpu && "$section" != priority && "$section" != quota && "$section" != all ]]; then
  printf 'Usage: %s [all|cpu|priority|quota]\n' "$0" >&2
  exit 2
fi

k version
k get nodes -o 'custom-columns=NODE:.metadata.name,CPU:.status.allocatable.cpu,MEMORY:.status.allocatable.memory'

if [[ "$section" == all || "$section" == cpu ]]; then
  printf '\n=== CPU requests and Pending ===\n'
  k create namespace lab-cpu-wait
  k apply -f scheduling/cpu.yaml
  wait_pod lab-cpu-wait cpu-blocker condition=Ready
  k apply -f scheduling/cpu-waiter.yaml
  wait_pod lab-cpu-wait cpu-waiter 'jsonpath={.status.phase}=Pending'
  k -n lab-cpu-wait get pod -o wide
  waiter=$(kubectl -n lab-cpu-wait get pod -l job-name=cpu-waiter -o 'jsonpath={.items[0].metadata.name}')
  await_text lab-cpu-wait "pod/$waiter" 'Insufficient cpu'
  k -n lab-cpu-wait delete job cpu-blocker
  k -n lab-cpu-wait wait --for=condition=complete job/cpu-waiter --timeout=100s
  k -n lab-cpu-wait get pod -o wide
  k -n lab-cpu-wait logs job/cpu-waiter
fi

if [[ "$section" == all || "$section" == priority ]]; then
  printf '\n=== PriorityClass and preemption ===\n'
  k create namespace lab-priority
  k apply -f scheduling/priority-classes.yaml
  k get priorityclass lab-low lab-high
  k apply -f scheduling/priority-low.yaml
  wait_pod lab-priority priority-low condition=Ready
  k -n lab-priority get pod -o wide
  k apply -f scheduling/priority-high.yaml
  k -n lab-priority wait --for=condition=complete job/priority-high --timeout=100s
  k -n lab-priority get job,pod -o wide
  k -n lab-priority get events --sort-by=.metadata.creationTimestamp
  events=$(kubectl -n lab-priority get events -o jsonpath='{range .items[*]}{.reason}{" "}{.message}{"\n"}{end}')
  high_uid=$(kubectl -n lab-priority get pod -l job-name=priority-high -o 'jsonpath={.items[0].metadata.uid}')
  [[ "$events" == *"Preempted by pod $high_uid"* ]]
  k -n lab-priority get pod -l job-name=priority-high -o 'custom-columns=NAME:.metadata.name,UID:.metadata.uid,PRIORITY:.spec.priority,PHASE:.status.phase'
  k -n lab-priority logs job/priority-high
  k -n lab-priority delete job priority-low --ignore-not-found
fi

if [[ "$section" == all || "$section" == quota ]]; then
  printf '\n=== ResourceQuota and admission ===\n'
  k create namespace lab-quota
  k apply -f scheduling/quota.yaml
  k -n lab-quota wait --for='jsonpath={.status.hard.requests\.cpu}=600m' resourcequota/cpu-budget --timeout=60s
  k apply -f scheduling/quota-first.yaml
  wait_pod lab-quota quota-first condition=Ready
  k -n lab-quota describe quota cpu-budget
  k apply -f scheduling/quota-second.yaml
  await_text lab-quota job/quota-second 'exceeded quota'
  k -n lab-quota get job,pod
  k -n lab-quota delete job quota-first
  k -n lab-quota wait --for=condition=complete job/quota-second --timeout=160s
  k -n lab-quota get job,pod
  k -n lab-quota describe quota cpu-budget
  k -n lab-quota logs job/quota-second
fi
