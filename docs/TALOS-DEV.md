# Talos dev: one PostgreSQL offering from GitLab to SQL

**WP2–WP5:** dùng `docs/OWNER-RUNBOOK.md` làm thứ tự chính. Các block full Foundation bên dưới là tham khảo, không dùng smoke `prefer`, không chép issuer smoke sang tenant, không chạy migration bằng binary cũ.

**Status:** a local review revision, not an installed or qualified cluster. This is a fresh, dedicated Talos sandbox path. Do not run against production, an existing KubeBlocks installation, or with real data. Commands that write to the cluster require the operator's explicit approval. Use a protected working directory (`umask 077`); never put DSNs, access tokens, Harbor credentials or kubeconfig into Git, CI output, or evidence.

## WP1 — Runtime độc lập (không dùng backend)

D1–D5 đã được duyệt về kiến trúc. Quyền đó không bao gồm ghi Git/registry, đổi tên hoặc thao tác cụm. Dùng phần này cho WP1; các mục 0–4 bên dưới là **profile đầy đủ** của Foundation, không chạy các lệnh backend/tenant hoặc cleanup ở đó cho WP1.

**Kiểm offline.** Ở checkout GitOps, copy `environments/dev/runtime.example.json` ra ngoài Git. Giữ `profile: runtime`; điền đúng **hai** repo GitLab nội bộ với SHA 40 ký tự và tên repo *hiện tại*, namespace Argo/operator/smoke riêng, storage class, registry/pull Secret và client image Harbor theo digest. `smoke_tls_secret` là tên Secret PKI phía server; `smoke_ca_configmap` chỉ chứa CA công khai phía client. Không điền giá trị khóa, credential, thông số backend, project namespace, issuer OIDC hoặc metadata DB. Không dùng `tests/config.local.json` để deploy. `CHECKOUTS` chỉ cần hai checkout chart sạch đúng SHA; không cần backend checkout hoặc GitLab online để render.

```bash
set -euo pipefail
umask 077
python3 scripts/dev.py "$DEV_CONFIG" --output "$DEV_OUT"  # thư mục mới ngoài Git
python3 scripts/check-render.py "$DEV_CONFIG" "$CHECKOUTS" --kube-version "$KUBE_VERSION" --image-list "$DEV_OUT/render-images.txt"
python3 scripts/check-harbor.py "$DEV_CONFIG" --plan > "$DEV_OUT/expected-digests.json"
python3 scripts/probe.py "$DEV_CONFIG" preflight > "$DEV_OUT/dns-rwo.json"
python3 scripts/bootstrap-reader.py "$DEV_CONFIG" --cluster pg-platform-smoke --credential-secret "$READER_SECRET" > "$DEV_OUT/reader-bootstrap.json"
python3 scripts/probe.py "$DEV_CONFIG" smoke --credential-secret "$READER_SECRET" > "$DEV_OUT/reader-probe.json"
```

Đầu ra Argo: `project-runtime`, `crds`, `operator`, `postgresql`; `smoke.json` là Cluster disposable **ngoài Argo**, chưa tạo trên cụm. Một operator chỉ watch smoke namespace. `--plan` chỉ liệt kê 7 digest nguồn + 1 client pin, không liên hệ Harbor. Không chạy Python với `-O`; không dùng `--fixture` để nghiệm thu pin source. Với lab, thay `KUBE_VERSION` fixture bằng version đã quan sát của cụm.

**Trên Talos dev — các bước để Quý tự chạy khi nghiệm thu, không phải kiểm tra source:**

1. Platform xác nhận sandbox sạch, GitLab có hai commit đúng pin, phạm vi 28 CRD/cluster RBAC, Argo và owner hiện tại. Chốt `DEV_CONTEXT`, `ARGO_NS`, `KB_NS`, `SMOKE_NS`, `PULL_SECRET`, `STORAGE_CLASS`, kiến trúc node và ngân sách (PVC preflight + data smoke). Kiểm CNI/DNS/CSI, chính sách reclaim, PSA và giới hạn mạng: Spilo có container UID 0; nếu bị từ chối thì dừng, không hạ policy. Talos chỉ pull qua Harbor được duyệt, không fallback public; CA GitLab cho Argo độc lập CA Harbor cho node. Storage, CA, credential do Platform cấp, không đưa vào output.
2. Chạy `bash scripts/check-cluster.sh --runtime-only` và `python3 scripts/check-harbor.py "$DEV_CONFIG" --arch "$TARGET_ARCH" --authfile "$HARBOR_AUTHFILE" > "$DEV_OUT/harbor-verified.json"`. Khóa tag mirror bất biến. Dùng skopeo thật trên máy được duyệt; thiếu digest, kiến trúc, TLS hoặc không đối chiếu được imageID thì dừng. Tạo riêng `dns-rwo.json`, chờ PVC Bound và Job Complete (§1). So imageID của client với digest lock, không chỉ kiểm image tag.
3. Dùng `k() { kubectl --context "$DEV_CONTEXT" "$@"; }`; xác nhận Argo đúng context. Tạo **chỉ** `project-runtime.json` + `crds.json`. Theo thứ tự §2, manual sync CRD (tất cả 28 Established) → operator (rollout Ready, ready endpoint cho webhook nào thật sự bật; conversion tắt ở profile này) → addon (đủ ClusterDefinition/ComponentDefinition/ComponentVersion Available). Đối chiếu Pod/imageID kể cả init/helper và source SHA. Không prune/force/adopt tài nguyên cũ. Không tạo `project-backend.json`.
4. Trước khi tạo smoke, DBA/PKI cấp Secret phía server ở `$SMOKE_NS` với `ca.crt`, `tls.crt`, `tls.key` và SAN khớp `pg-platform-smoke-postgresql-postgresql.<smoke_namespace>.svc.<cluster_domain>`; ConfigMap public `ca.crt` từ cùng trust chain cho client. `smoke.json` chọn `tls: true` và issuer `UserProvided`. Thử server dry-run rồi tạo duy nhất smoke Cluster. Chạy `bash scripts/check-database.sh "$SMOKE_NS" pg-platform-smoke` và dùng `scripts/check-runtime-images.py` như §2 cho **ảnh thực**; kiểm generation hiện tại, Pod Ready, PVC Bound, EndpointSlice ready, nguồn pull/CNI và nhãn PSA. Lấy thêm TSV `pod/image/imageID` cho operator và Jobs client bằng cùng phép chiếu status ở `check-database.sh`; không bỏ qua init container. Không lưu toàn bộ Pod/Secret.
5. DBA cấp Secret ứng dụng riêng `$READER_SECRET` ở smoke namespace (`username=dbaas_dev_reader`, mật khẩu ngẫu nhiên theo quy ước §4). Operator nền tảng, không phải app, được chạy `reader-bootstrap.json` một lần rồi chờ `job/dbaas-dev-create-reader` Complete; sau lỗi dở dang phải đối soát role trước khi retry. Chạy `reader-probe.json`, chờ `job/dbaas-dev-smoke` Complete và log `SELECT 1 OK`. Probe kiểm `current_user` và cờ đặc quyền, chỉ nhận Secret ứng dụng, kết nối `verify-full` với CA công khai; Job bootstrap đặc quyền **không** phải bằng chứng SQL ứng dụng. Sai SAN/CA hoặc không có TLS thì dừng, không đổi xuống `prefer`. Thu kết quả đã lọc và mốc thời gian; không gửi giá trị Secret. Chưa có biên bản thật thì WP1 chưa PASS.

**Rollback/dừng:** dừng trước bước tiếp, không tự xóa CRD, namespace hoặc PVC; không dùng prune hoặc gỡ policy. Chỉ thu hồi Jobs, role/Secret, smoke Cluster/PVC đã liệt kê nếu được cấp quyền cleanup riêng và đã kiểm reclaim policy. Không đụng DB khác. **Nối backend sau WP1:** giữ tên/release/namespace/SHA của ba Application và owner CRD. Cấu hình full bổ sung project/backend, cập nhật watch list của *cùng* operator theo diff có duyệt (có thể rollout Deployment), thêm AppProject và Application backend. Không reinstall nền tảng; không nhập spec TLS/Secret của smoke sang tenant hoặc dùng bản `--offering-from` của WP1. Tenant cần intent/cert riêng và bằng chứng kết nối riêng.

**Checkpoint local — `WP1 SOURCE READY / TALOS NOT RUN`.** Với Helm `v3.22.1`, capability Kubernetes fixture `1.32.0`, dưới `unshare -n`, `python3 -m unittest discover -s tests -v` đạt 9/9. `check-render.py` (không `--fixture`) kiểm hai checkout sạch đúng pin, 28 CRD + 39 object operator + 11 object addon, không có backend; profile đầy đủ vẫn render thêm 7 object backend. Danh mục render khớp 8 ref trong `check-harbor.py --plan`; smoke hợp lệ theo schema Cluster v1 của CRD pin. Đây không phải imageID, TLS, CNI/CSI, webhook readiness hoặc `SELECT 1` trên Talos. Quý tự thực hiện mục **Trên Talos dev** khi nghiệm thu; kết quả là `RUNTIME PENDING`, không chặn phần source WP2–WP5. `SOURCE READY` chỉ nói về revision và các bài kiểm local nêu ở đây. Chỉ ghi `TALOS VERIFIED` khi có bằng chứng của cụm cho đúng revision; `RELEASE QUALIFIED` cần thêm diễn tập và bằng chứng staging trên chính bộ artifact được promote.

### Chuyển tên repo sau WP1 — danh sách cần đổi, chưa áp dụng

| Checkout dùng ở WP1 | GitHub đích (owner `solution156`) | GitLab đích (path, không suy đoán host) |
|---|---|---|
| `kubeblocks-runtime` | `solution156/kubeblocks-operator` (đổi tên) | `dbaas/engine/kubeblocks-operator` |
| `kubeblocks-addons` | `solution156/kubeblocks-addons` (giữ) | `dbaas/engine/kubeblocks-addons` |
| `dbaas-control-plane` | `solution156/dbaas-control-plane` (giữ) | `dbaas/platform/control-plane` |
| `dbaas-gitops` | `solution156/dbaas-gitops` (giữ) | `dbaas/delivery/gitops` |

Rà trên cây Git và cấu hình remote local: runtime `1bfc94f6`, addon `82692e31`, backend `19d49c96`, GitOps `01982b8d` + diff WP1. Chưa kiểm settings GitHub/GitLab, Runner, Harbor hoặc Argo live.

| Nơi tham chiếu | Việc cần làm khi cutover được duyệt |
|---|---|
| `dbaas-gitops/scripts/dev.py` → `AppProject.spec.sourceRepos` và `Application.spec.source.repoURL` | Validator hiện đòi tên cuối `kubeblocks-runtime.git`, `kubeblocks-addons.git`, `dbaas-control-plane.git`. Tách tên checkout khỏi path GitLab cho cả 3 nguồn, kiểm đúng group/subgroup và SHA; không mở regex cho mọi project. Khai báo đúng URL trong **site config ngoài Git**, sinh lại allowlist + repoURL cùng đợt, giữ nguyên name/destination/chart path. GitOps không phải chart source thứ tư của generator: đổi URL ở nơi bootstrap/root app hoặc runner lấy *chính* repo GitOps. Nơi đó chưa xác minh live. |
| `dbaas-gitops/scripts/check-render.py`, `tests/config.local.json`, `environments/dev/{runtime.example.json,config.example.json}` | Bảng `names` là thư mục local, không phải GitLab path: nếu tiếp tục dùng alias checkout cũ thì giữ, nếu đổi folder thì đổi mapping và runbook cùng nhau. Fixture chứa URL giả theo tên cũ: bổ sung case cho tên mới trước cutover. Hai config mẫu là ô trống, không có URL thật để thay. |
| `dbaas-gitops/argocd/projects/dev.yaml.example`, `environments/dev/control-plane.yaml.example` | Mẫu Foundation cũ chứa URL GitHub backend, không phải nguồn hiện hành; đánh dấu lịch sử/không apply. Nếu site còn dùng, phải đổi cả sourceRepos và repoURL, pin SHA tương ứng trước khi bật. Không chạy song song hai owner. |
| `dbaas-control-plane/.gitlab-ci.yml`, `scripts/build-dev.sh`, `scripts/check-runner-inputs.sh`; `.github/workflows/` trong hai repo engine | Không tìm thấy CI include hardcode `solution156/kubeblocks-runtime` hoặc tên downstream cũ cần thay trong các workflow đã rà. Image đích do `HARBOR_IMAGE_REPO` cấp, không suy ra từ tên project. Rà project/group variables, protected refs, runner assignment, mirror/webhook, deploy keys, job-token allowlists và include/trigger của consumer ngoài bốn repo. Không đổi Harbor path/digest hoặc URL upstream `apecloud/*` theo tên mirror. |
| Remote fetch/push của bốn checkout | `origin` hiện là GitHub `solution156/<tên checkout>` ở cả bốn. Khi được duyệt, chỉ origin runtime đổi sang `solution156/kubeblocks-operator`; `upstream` runtime/addon vẫn là `apecloud/kubeblocks` / `apecloud/kubeblocks-addons`. Nếu thêm remote GitLab, dùng đúng host được cấp + path ở bảng; không ghi đè origin hoặc tự đổi ba repo GitHub còn lại. |
| `dbaas-control-plane/README.md`, `docs/architecture/product-blueprint.md`, GitOps `README.md`, `docs/TALOS-DEV.md`; tài liệu handoff local | Sửa chỉ dẫn checkout/clone/bootstrap cho người vận hành và liên kết hiện hành. Các trích dẫn WP0 `repo/path@SHA`, checksum, tag upstream và ghi nhận lịch sử phải giữ được truy xuất; thêm bảng đối chiếu thay vì sửa lại lịch sử. `go.mod` và imports dùng module GitHub backend giữ nguyên; `charts/dbaas-control-plane` là path chart, không phải remote. |

**Thứ tự chuyển đề nghị (một thay đổi riêng, không thực thi tại WP1):**

1. Chủ repo xác nhận host/quyền, đích không xung đột, consumer ngoài repo, thiết lập branch/CI/Argo/registry và cửa sổ dừng sync; chụp SHA/ref, URL/allowlist và inventory cũ đã lọc.
2. Sau phê duyệt mới rename mirror GitHub runtime, provision/transfer GitLab đúng subgroup và chuyển refs đã duyệt. Kiểm từng SHA/đối tượng ở đích, quyền tối thiểu và clone/read qua CA thật. Giữ đường cũ khả dụng đến khi xác nhận; không dựa vào redirect.
3. Đổi remote local trong đợt được duyệt. Sửa validator/mapping và fixture, cấu hình CI/CD phụ thuộc project path rồi chạy lại test + render với source mới, so object identity/image/digest với baseline. Không rename chart, Kubernetes release hoặc `ComponentDefinition`.
4. Đăng ký credential/CA URL mới cho Argo; cho phép **cả** nguồn cũ và mới trong cửa sổ chuyển. Cập nhật root/bootstrap GitOps, rồi từng Application `repoURL` + SHA, so manifest không đổi ngoài nguồn. Manual sync chỉ sau approval riêng; nếu lỗi thì dừng, quay lại URL/ref cũ, không prune/reinstall. Khi các consumer và trạng thái target đã xác nhận mới bỏ allowlist/keys cũ và hoàn tất tài liệu.

## 0. Source, CI and artifacts

Use the four approved Git SHAs on the target **internal GitLab** only after checking that each ref is accessible there; a local or GitHub ref is not that evidence. Check exact SHA before build, after push, and from the Argo UI/CLI once the app is registered. `kubeblocks-runtime/deploy/crd-release` is a plain manifest path; chart paths are `deploy/helm`, `addons/postgresql`, `charts/dbaas-control-plane` in their owning repos. `dbaas-gitops` generates AppProjects and Applications; it doesn't copy the charts. Backend API/worker are two Deployments from the same image. Worker alone owns tenant `Cluster` writes. Controller → Pod/PVC/Service; client → SQL. Portal/admin can share a later frontend; split proxy, agent or controller only for a real boundary in permissions, functionality or release cycle.

- Backend: after review, authorize a protected ref and trusted dedicated `dbaas-internal-shell` runner with Go per `go.mod`, Docker, Python 3, skopeo, Trivy, openssl. No untrusted projects on this runner. Provide internal `GOPROXY` without public fallback, pre-load `POSTGRES_TEST_IMAGE` by digest, configure Docker/runner trust for Harbor/internal proxy, and import a fresh approved Trivy DB to the runner cache. `GO_IMAGE` is the approved digest on the same Harbor; if the builder does not trust the Go proxy CA, prepare an approved internal builder that does. `TARGET_ARCH` is the observed Talos worker architecture. Set `HARBOR_IMAGE_REPO`, `HARBOR_ROBOT_USER` and `HARBOR_ROBOT_PASSWORD` through protected secrets; do not enable debug tracing. Run `verify`, then manually run `build_dev`; capture `build-evidence/image.txt` and `source-sha.txt`, scan and SBOM. Tag `<commit>-<arch>` must be immutable; Argo uses the digest. No runner Kubernetes credentials. This change does not provision a runner or Harbor project.
- Runtime & addon: mirror the seven source refs from `environments/dev/upstream-images.json` with digests preserved, subject to approval/scan and allowed architecture; e.g. on a permitted import host, `skopeo copy --all --preserve-digests docker://SOURCE_REPO@APPROVED_DIGEST docker://HARBOR_HOST/apecloud/NAME:UPSTREAM_TAG`. Enforce tag immutability before jobs run. Do not substitute a rebuilt operator image for this pin; chart changes alone do not require one. Import a separately approved PostgreSQL client image by digest (`psql`, `/bin/sh`, `getent`, non-root 65532 supported). Runtime refs verified in source registries are not evidence of Harbor content.

```bash
umask 077
cp environments/dev/config.example.json "$DEV_CONFIG"  # outside all four repos; fill actual values
python3 scripts/dev.py "$DEV_CONFIG" --output "$DEV_OUT" # must be a new directory
# CHECKOUTS contains the three CLEAN repos at their pinned SHA. Run with GitLab-only or no egress after checkout.
python3 scripts/check-render.py "$DEV_CONFIG" "$CHECKOUTS" --kube-version "$SERVER_VERSION" \
  --image-list "$DEV_OUT/images.txt"
python3 scripts/check-harbor.py "$DEV_CONFIG" --arch "$TARGET_ARCH" --authfile "$HARBOR_AUTHFILE" \
  > "$DEV_OUT/harbor-verified.json"
```

`tests/config.local.json` is a render fixture only. `*_NS`, `STORAGE_CLASS`, `PULL_SECRET` used below must match `$DEV_CONFIG`. `SERVER_VERSION` can be read with `kubectl --context "$DEV_CONTEXT" version -o json | jq -er .serverVersion.gitVersion`. Paths and names are deliberately not filled with site defaults. Tool host needs bash, kubectl (compatible with server), argocd CLI, jq, Python 3 with PyYAML, Helm, psql, skopeo and openssl. Use only approved internal copies on the isolated network. `SERVER_VERSION` is the observed Kubernetes version; local `--kube-version` testing does not qualify a Talos version.

## 1. Talos/Argo preflight

You can start the read-only kube-context, node and Argo inventory here before CI produces an image. The generated active probe requires the approved Harbor client image.

Confirm `$DEV_CONTEXT` points to the approved Talos API endpoint (`kubectl --context "$DEV_CONTEXT" config get-contexts` and `kubectl --context "$DEV_CONTEXT" cluster-info`); on a managed workstation verify Talos version and nodes with `talosctl --context "$TALOS_CONTEXT" --nodes "$TALOS_NODES" version`. Review Kubernetes version, Ready nodes, eligible worker architecture/taints, CNI/CSI health, DNS, API and IdP/metadata routes, registry trust and resource budget. Do not change node config from this runbook without approval. Install Harbor CA via the Talos registry configuration for that Talos version (`RegistryTLSConfig` with PEM `ca` on versions with the dedicated document; older versions use `machine.registries.config.<host>.tls.ca` with base64 PEM); no TLS bypass. Keep repo-server GitLab CA separate (`argocd-tls-certs-cm` or `argocd cert add-tls`). Review namespace admission: the PostgreSQL 1.0.2 addon runs Spilo components as UID 0; do not silently lower Pod Security. Use approved dedicated dev namespaces and baseline policies; allow DNS, backend metadata/IdP/API, KubeBlocks/Patroni needs and explicit SQL client ingress. The GitOps bundle does not assume an implementation of the target CNI or customer NetworkPolicy.

If Argo is absent, stop before app work and have platform bootstrap its approved version: pre-import rendered namespaced Argo install manifests, CRDs and all referenced images to the internal distribution channel, verify checksum/digests, then install using the platform's approved tool/ownership (not this DBaaS install). Wait for app CRDs Established and Argo repo-server/controller/server ready. Verify the `Application` CRD supports `.spec.source.helm.valuesObject` and `ClientSideApplyMigration=false` as documented for the installed release (stop and review the generated CRD Application otherwise); the CRD-only application must use pure SSA without the legacy last-applied annotation for large schemas. Register only the private GitLab sources with least-privilege read credentials and valid TLS. Check Argo resource tracking/RBAC and grant application-controller the listed kinds/destinations, including cross-namespace Role/RoleBinding in the project namespace. Use a dedicated dev Argo instance or approved annotation-based tracking so chart labels aren't overwritten. Repo-server needs internal GitLab access, no public Helm/dependency egress.

Create the four approved workload namespaces via platform ownership and populate the same Harbor pull Secret name in each (out-of-band). Check that no existing KubeBlocks CRDs/operator/addon or smoke/tenant Cluster would be adopted. Run the read-only script and then the approved disposable DNS/RWO probe:

```bash
export DEV_CONTEXT ARGO_NS KB_NS SMOKE_NS PROJECT_NS BACKEND_NS STORAGE_CLASS PULL_SECRET
k() { kubectl --context "$DEV_CONTEXT" "$@"; }
bash scripts/check-cluster.sh
python3 scripts/probe.py "$DEV_CONFIG" preflight > "$DEV_OUT/preflight.json"
k create -f "$DEV_OUT/preflight.json"
k -n "$SMOKE_NS" wait pvc/dbaas-dev-preflight --for=jsonpath='{.status.phase}'=Bound --timeout=300s
k -n "$SMOKE_NS" wait job/dbaas-dev-preflight --for=condition=Complete --timeout=300s
k -n "$SMOKE_NS" logs job/dbaas-dev-preflight
# After recording DNS + RWO evidence and confirming its reclaim policy:
k -n "$SMOKE_NS" delete job/dbaas-dev-preflight
k -n "$SMOKE_NS" delete pvc/dbaas-dev-preflight
```

A pull must succeed from the actual Talos worker (Always policy); check node scheduling/architecture, PVC writer FSGroup support and resulting logs. Do not infer full Pod Security compatibility from the non-root probe. Database Pods and runtime are separately verified below.

## 2. Bootstrap only in this order

First create only AppProjects and the CRD Application. Confirm Argo is logged into the server managing the stated dev context. For each app, `argocd app get "$app" --hard-refresh`, `argocd app manifests "$app"`, review manifests/ownership/images/hook absence, then `argocd app sync "$app"` **without `--prune`, `--force` or autosync**. Run these commands one stage at a time. If the Argo project or a resource is already present with another owner, stop and review. Capture desired SHA and `argocd app manifests` hash (do not put live Secrets in evidence).

1. `k create -f "$DEV_OUT/project-runtime.json" -f "$DEV_OUT/project-backend.json" -f "$DEV_OUT/crds.json"`. Sync `dbaas-talos-dev-crds`. Extract the 28 names from the verified CRD asset using your YAML tool and check each via `k wait --for=condition=Established crd/NAME --timeout=180s`. `clusters.apps.kubeblocks.io` must serve/store `v1`; inspect `spec.conversion` and `status.storedVersions`. No existing v1alpha1 stored objects in this first install. CRDs for disabled controllers are schemas only.
2. `k create -f "$DEV_OUT/operator.json"`; sync `dbaas-talos-dev-operator`. `k -n "$KB_NS" rollout status deployment/dbaas-talos-dev-operator-kubeblocks --timeout=300s`. Compare actual Pod startup and imageIDs to Harbor evidence. Helm `--skip-crds` is set and source CRDs are already excluded by `.helmignore`. No jobs for conversion/cleanup; internal addon controller and DataProtection are off. Upstream `.Release.IsUpgrade` pre-hook is not executed by this Argo template path.
3. `k create -f "$DEV_OUT/postgresql.json"`; sync `dbaas-talos-dev-postgresql`. Repo-server must render the vendored unpacked `charts/kblib` without dependency downloads. Wait for `clusterdefinition/postgresql`, `componentdefinition/postgresql-17-1.0.2` and `componentversion/postgresql`: `k wait --for=jsonpath='{.status.phase}'=Available <resource/name> --timeout=180s`. Read ComponentVersion images against Harbor evidence. Inspect `ComponentDefinition` Spilo security context and use admission dry-run/approved policy; do not assume `Synced` is DB ready.
4. Platform smoke is a separate namespace and is not in Argo. Review and run:

```bash
k create --dry-run=server -f "$DEV_OUT/smoke.json"
k create -f "$DEV_OUT/smoke.json"
bash scripts/check-database.sh "$SMOKE_NS" pg-platform-smoke | tee "$DEV_OUT/smoke-k8s.txt"
# The first two output sections are wait messages and a boolean; select TSV rows for the image check.
awk -F '\t' 'NF==3' "$DEV_OUT/smoke-k8s.txt" > "$DEV_OUT/smoke-images.tsv"
python3 scripts/check-runtime-images.py "$DEV_OUT/harbor-verified.json" "$DEV_OUT/smoke-images.tsv"
python3 scripts/probe.py "$DEV_CONFIG" smoke > "$DEV_OUT/smoke-sql.json"
k create -f "$DEV_OUT/smoke-sql.json"
k -n "$SMOKE_NS" wait job/dbaas-dev-smoke --for=condition=Complete --timeout=300s
k -n "$SMOKE_NS" logs job/dbaas-dev-smoke  # exact gate: SELECT 1 OK
k -n "$SMOKE_NS" get clusters.apps.kubeblocks.io/pg-platform-smoke -o json > "$DEV_OUT/smoke-observed.json"
python3 scripts/dev.py "$DEV_CONFIG" --offering-from "$DEV_OUT/smoke-observed.json" > "$DEV_OUT/offering.json"
```

Check PVC Bound, Pod Ready, EndpointSlice ready and SQL via a client Pod in the isolated namespace. Do not register the offering if any fail. The offering tool requires a Running, generation-matched smoke spec; run it only after SQL succeeds. It checks exact resolved component/version and canonical quantities, strips server defaults not owned by the product, and lets the worker set `DoNotTerminate`. SQL in the isolated fake-data demo does not assert fully verified database TLS; the API and metadata connection do require verified TLS. Debug failed Jobs/events by reviewing targeted summaries, never Secret values or Pod env dumps.

## 3. Metadata and backend

**WP2 SOURCE READY / TALOS NOT RUN.** Cả hai đường schema bên dưới đã chạy qua HTTP → API role → worker role → TLS adapter fixture với retry, fence và UID; 19 PASS mỗi DB, không skip. Không dùng số liệu này để mở lưu lượng thật. Bài `bash scripts/test-postgres.sh --schema-only` (chạy trong checkout backend với `POSTGRES_TEST_IMAGE` là digest PostgreSQL 17 đã cache) đã đạt trên DB mới và trên fixture `001` có hai instance, một operation `succeeded` và một `blocked`. Kiểm giữ nguyên ID, UID/fence, khóa replay, audit và tổng quota, bỏ ràng buộc một operation cho cả đời instance. `002_product_foundation.sql` yêu cầu bảng tạm `wp2_domain_map(tenant_id, domain_id, domain_name)` do chủ dữ liệu xác nhận trong cùng phiên nếu đã có tenant. Kết quả này không chứng minh worker/API tương thích, cạnh tranh quota, di chuyển vật lý, SQL tenant hay khả năng phục hồi dữ liệu thật; không ghép binary `001` với `002`.

**Ranh giới phiên bản:** lệnh đăng ký dưới đây chỉ cho DB mới và source WP3; WP3 chưa được duyệt để triển khai. Với Foundation đã có dữ liệu, không chạy block bootstrap này. Không chạy lại `001` nếu schema đã tồn tại. Đặc biệt không khởi động worker cũ trên schema đã nhận operation mới. Với metadata đã có dữ liệu: DBA phải sao lưu, **thử khôi phục vào DB cô lập**, đóng ghi API, drain tất cả worker (kể cả worker ngoài Talos) và xác minh không còn lease hoạt động trước khi đổi schema. Lưu số liệu tenant/project/instance/operation/audit, quota đang giữ, UID và placement để đối chiếu sau migration. Nếu thiếu bản khôi phục đã thử, phát hiện lệch owner/quota/UID, hoặc không xác định được worker nào còn ghi: **dừng**. Không dùng `helm rollback` để hồi phục dữ liệu; sau khi đã phát sinh ghi ở định dạng mới, giữ write fence và chọn forward-fix hoặc phục hồi vào DB riêng rồi đối soát workload trước khi chuyển kết nối. Các lệnh triển khai dưới đây dành cho Quý, không phải bước agent chạy trên cluster.

Provision a **separate existing PostgreSQL metadata service**, TLS verified (`sslmode=verify-full`, DNS matches cert), and choose a migration/schema owner. Using approved DBA tooling, provision distinct login roles `dbaas_api` and `dbaas_worker` (no ownership, no superuser or BYPASSRLS) and set passwords via `\password` or secret manager. Supply migration owner's connection via approved client configuration (`PGSERVICE`, `PGPASSFILE`, proper CA); do not pass passwords on the command line. Confirm `dbaas` schema does not exist for this first migration and record migration checksum/revision before applying. Run the migration once, not through a hook on every sync.

```bash
psql -X -v ON_ERROR_STOP=1 -f "$BACKEND_CHECKOUT/migrations/001_foundation.sql"
psql -X -v ON_ERROR_STOP=1 -f "$BACKEND_CHECKOUT/migrations/002_product_foundation.sql"
psql -X -v ON_ERROR_STOP=1 -f "$BACKEND_CHECKOUT/migrations/003_catalog_access.sql"
# Actual selected UUIDs and OIDC issuer/subject from an approved client/access token.
psql -X -v ON_ERROR_STOP=1 \
  -v domain_id="$DOMAIN_ID" -v domain_name="$DOMAIN_NAME" -v admin_issuer="$ADMIN_ISSUER" -v admin_subject="$ADMIN_SUBJECT" -v admin_client_id="$ADMIN_CLIENT_ID" \
  -v tenant_id="$TENANT_ID" -v cluster_id="$CLUSTER_ID" -v project_id="$PROJECT_ID" \
  -v region="$DEV_REGION" -v project_namespace="$PROJECT_NS" -v issuer="$OIDC_ISSUER" \
  -v subject="$OIDC_SUBJECT" -v worker_login=dbaas_worker \
  -v offering_spec="$(cat "$DEV_OUT/offering.json")" -f "$BACKEND_CHECKOUT/scripts/talos-dev-register.sql"
```

Create separate API/worker DB Secrets in `$BACKEND_NS`, each with `dsn` and optional `ca.crt` (DSN `sslrootcert=/run/db/ca.crt` for private CA). Create the TLS Secret (`tls.crt`/`tls.key`, certificate SAN for chosen API hostname); optional OIDC CA Secret has `ca.crt`. Issuer exact HTTPS, audience scoped to this API, discovery/JWKS reachable from API, `at+jwt`/`application/at+jwt` access token not ID token. Project namespace must be empty of Cluster objects. `CLUSTER_ID`, issuer, DB Secret names must match `$DEV_CONFIG`/binding. Verify service account RLS and worker least privilege (`kubectl auth can-i` get/create Cluster in project; no patch, delete, Secret read, or provisioning in smoke namespace). Worker and API RBAC remain separate.

`k create -f "$DEV_OUT/backend.json"`, then review repo-server manifests, sync `dbaas-talos-dev-backend`. `k -n "$BACKEND_NS" rollout status deployment/dbaas-talos-dev-backend-api --timeout=300s` and analogous `...-worker`; API `/readyz` must succeed via HTTPS. Verify image IDs for the backend and worker; a worker Pod rollout alone doesn't prove DB queue processing. Use a certificate-valid private route (possibly approved loopback port-forward mapped to API TLS SAN; no `-k`).

## 4. API replay and tenant SQL

Use a mode-0600 short-lived access-token file from your IdP; do not paste a token into a command or log. Choose `DENIED_PROJECT_ID` outside the principal's memberships; to prove isolation from an existing project, use a DBA-verified existing test project without a membership (can be seeded in a separate isolated authorization test; an unknown UUID only proves the uniform not-found response). Generate `IDEMPOTENCY_KEY` once (`python3 -c 'import uuid; print(uuid.uuid4())'`) and retain it for the retry. The smoke script does no cluster writes except calling the intended business API; runtime is isolated synthetic-only.

```bash
python3 scripts/api-smoke.py "$DEV_CONFIG" --api-url "$API_URL" --api-ca "$API_CA" \
  --token-file "$TOKEN_FILE" --project-id "$PROJECT_ID" --denied-project-id "$DENIED_PROJECT_ID" \
  --idempotency-key "$IDEMPOTENCY_KEY" --context "$DEV_CONTEXT" > "$DEV_OUT/api-gate.json"
CLUSTER=$(jq -er .cluster "$DEV_OUT/api-gate.json")
bash scripts/check-database.sh "$PROJECT_NS" "$CLUSTER" | tee "$DEV_OUT/tenant-k8s.txt"
awk -F '\t' 'NF==3' "$DEV_OUT/tenant-k8s.txt" > "$DEV_OUT/tenant-images.tsv"
python3 scripts/check-runtime-images.py "$DEV_OUT/harbor-verified.json" "$DEV_OUT/tenant-images.tsv"
```

Same operation ID and instance ID across two creates; exactly one worker-labeled `Cluster` owned by that intent, get/create outside membership should return 404. SQL client must **not** use the generated PostgreSQL superuser for the tenant acceptance test. Via the secret manager create `$READER_SECRET` in `$PROJECT_NS` with keys `username`=`dbaas_dev_reader`, `password`=approved random lowercase hex (32+ chars). Run the platform-only role bootstrap Job, which reads the generated admin Secret by reference, creates the login, and is deleted immediately after success. Do not expose the bootstrap Job's pod exec/logs or Secret read rights to an app team. If it partially fails, inspect role state as DBA before retrying; don't recreate/drop blindly.

```bash
python3 scripts/bootstrap-reader.py "$DEV_CONFIG" --cluster "$CLUSTER" --credential-secret "$READER_SECRET" > "$DEV_OUT/reader.json"
k create -f "$DEV_OUT/reader.json"
k -n "$PROJECT_NS" wait job/dbaas-dev-create-reader --for=condition=Complete --timeout=120s
k -n "$PROJECT_NS" delete job/dbaas-dev-create-reader
python3 scripts/probe.py "$DEV_CONFIG" tenant --cluster "$CLUSTER" --credential-secret "$READER_SECRET" > "$DEV_OUT/tenant-sql.json"
k create -f "$DEV_OUT/tenant-sql.json"
k -n "$PROJECT_NS" wait job/dbaas-dev-tenant --for=condition=Complete --timeout=300s
k -n "$PROJECT_NS" logs job/dbaas-dev-tenant    # SELECT 1 OK
```

If cross-namespace deny is installed, run a credential-free TCP probe from an untrusted namespace with approved tooling and assert it is denied while the authorized client succeeds; check unauthorized role access separately. Passing OIDC/RLS tests is not passing network isolation. Retain sanitized records: context/versions, app Git SHAs, Harbor manifest and actual imageIDs, reconcile generations, PVC/endpoint, idempotency, denied-path result and the two SQL logs. Do not enable app team access or real data before isolation, TLS policy and restore evidence.

Cleanup: only approved disposable Jobs/PVC and platform smoke `Cluster` with `Delete`; confirm StorageClass reclaim behavior. Tenant `Cluster` is `DoNotTerminate` by design; no delete endpoint yet, do not bypass it or delete CRDs/namespace as a shortcut. To reset, use a fresh disposable environment or an explicit DBA/platform retirement procedure. Never `helm uninstall` an Argo-owned installation.

## References for version-dependent steps

- [Talos RegistryTLSConfig](https://docs.siderolabs.com/talos/v1.13/reference/configuration/cri/registrytlsconfig): switch to the installed Talos version before selecting the registry CA field.
- [Argo Helm inputs](https://argo-cd.readthedocs.io/en/stable/user-guide/helm/), [sync options](https://argo-cd.readthedocs.io/en/stable/user-guide/sync-options/), [private repo TLS](https://argo-cd.readthedocs.io/en/stable/user-guide/private-repositories/): select the deployed release's docs.
- [GitLab protected variables](https://docs.gitlab.com/ci/variables/); use the internal GitLab version's settings. See [release checklist](RELEASE.md) for upgrade/promotion gates.

Platform approval of those versions and settings is an input, not inferred from local rendering.
