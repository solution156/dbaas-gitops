#!/usr/bin/env bash
# Read-only Kubernetes workload evidence; does not test SQL.
set -euo pipefail
: "${DEV_CONTEXT:?}"
ns=${1:?namespace}; db=${2:?cluster name}; time_limit=${DBAAS_WAIT:-600s}
k() { kubectl --context "$DEV_CONTEXT" -n "$ns" "$@"; }
k wait --for=jsonpath='{.status.phase}'=Running "clusters.apps.kubeblocks.io/$db" --timeout="$time_limit"
k get "clusters.apps.kubeblocks.io/$db" -o json | jq -e '.status.observedGeneration==.metadata.generation'
label="app.kubernetes.io/instance=$db"
k wait pod -l "$label" --for=condition=Ready --timeout="$time_limit"
k wait pvc -l "$label" --for=jsonpath='{.status.phase}'=Bound --timeout="$time_limit"
k get endpointslices -l "kubernetes.io/service-name=$db-postgresql-postgresql" -o json \
  | jq -e 'any(.items[]; any(.endpoints[]; .conditions.ready==true and (.addresses|length)>0))'
k get pod -l "$label" -o json | jq -r '.items[] | .metadata.name as $p | (.status.initContainerStatuses // []) + (.status.containerStatuses // []) | .[] | [$p,.image,.imageID] | @tsv'
