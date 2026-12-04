#!/usr/bin/env bash
# Read-only preflight. Storage / CNI / pulls still need the active probe in the runbook.
set -euo pipefail
: "${DEV_CONTEXT:?Select the approved Talos sandbox context}"
: "${ARGO_NS:?}" "${KB_NS:?}" "${SMOKE_NS:?}" "${STORAGE_CLASS:?}" "${PULL_SECRET:?}"
namespaces=("$KB_NS" "$SMOKE_NS")
if (( $# == 0 )); then
  namespaces+=("${PROJECT_NS:?}" "${BACKEND_NS:?}")
elif [[ $# != 1 || $1 != --runtime-only ]]; then
  printf '%s\n' 'Usage: check-cluster.sh [--runtime-only]' >&2; exit 2
fi
k() { kubectl --context "$DEV_CONTEXT" "$@"; }
k config get-contexts "$DEV_CONTEXT"
k version -o json | jq -e '.serverVersion.gitVersion'
k get nodes -o json | jq -e '
  .items | select(length > 0)
  | if all(.[]; any(.status.conditions[]; .type=="Ready" and .status=="True"))
    then map({node:.metadata.name,os:.status.nodeInfo.osImage,arch:.status.nodeInfo.architecture,kubelet:.status.nodeInfo.kubeletVersion,taints:(.spec.taints // [])})
    else error("node not Ready") end'
for ns in "${namespaces[@]}"; do
  k get ns "$ns" -o json | jq -e '{namespace:.metadata.name, admission:(.metadata.labels // {} | with_entries(select(.key|startswith("pod-security.kubernetes.io/"))))}'
  k -n "$ns" get secret "${PULL_SECRET:?}" -o jsonpath='{.type}' | grep -qxF 'kubernetes.io/dockerconfigjson'
done
k get storageclass "$STORAGE_CLASS" -o 'custom-columns=NAME:.metadata.name,PROVISIONER:.provisioner,BINDING:.volumeBindingMode,RECLAIM:.reclaimPolicy'
k -n kube-system get ds,deploy,pod -o wide
k get crd applications.argoproj.io appprojects.argoproj.io
k -n "$ARGO_NS" get deploy,statefulset
# If installing fresh, an existing core CRD is an adoption decision, not permission to take it over.
existing=$(k get crd clusters.apps.kubeblocks.io --ignore-not-found -o name)
if [[ -n "$existing" ]]; then
  printf '%s\n' "Existing KubeBlocks CRD: stop and review ownership before first sync" >&2; exit 1
fi
