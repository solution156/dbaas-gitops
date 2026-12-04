# Runbook của Quý: DBaaS từ source đến nghiệm thu Talos

**Dùng cho sandbox có dữ liệu tổng hợp.** Trạng thái bàn giao: **WP5 SOURCE READY / RUNTIME PENDING**. Bộ `--review` chỉ để kiểm file, không deploy. Các lệnh dưới đây dành cho người có phê duyệt site; không có lệnh nào tự cấp quyền đẩy Git/OCI hoặc phát hành. Khôi phục PostgreSQL là **logical, có người vận hành**; profile này tắt KubeBlocks DataProtection controller và backup assets của addon. CRD hiện diện, bài test PostgreSQL local và worker đọc lại UID trên fixture không phải nghiệm thu DataProtection trên Talos. Nếu site yêu cầu DataProtection native/PITR thì dừng: cần profile và bài nghiệm thu riêng. Không có SLA/HA ngầm định.

## 0. Chốt đầu vào và quyền ghi

| Chủ sở hữu | Điền ngoài Git trước khi chạy |
|---|---|
| Platform | Bốn checkout đã review; GitLab URL/SHA 40 ký tự và CA GitLab cho Argo; `$CHECKOUTS`, `$GITOPS`, `$BACKEND_CHECKOUT`, `$DEV_CONTEXT`, `$ARGO_NS`, `$KB_NS`, `$SMOKE_NS`, `$PROJECT_NS`, `$BACKEND_NS`, `$KUBE_VERSION`, `$TARGET_ARCH`, `$STORAGE_CLASS`/reclaim, DNS/CNI/PSA, giới hạn tài nguyên, nhóm on-call. Export các biến mà `check-cluster.sh`/`check-database.sh` đọc. |
| Registry/PKI | `$HARBOR`, `$HARBOR_AUTHFILE` chỉ đọc, `$PULL_SECRET` từng namespace, CA Harbor cho Talos/runner/import host, digest backend/client/Authentik, khóa tag mirror; SAN và CA cho API, metadata/IdP SQL và từng tenant. SHA chart và digest manifest OCI là hai giá trị khác nhau. |
| Identity | VM riêng, PostgreSQL riêng ngoài tenant, TLS reverse proxy; hai issuer cùng origin, hai public client khác nhau, callback HTTPS chính xác, audience API khác client ID, scope API, một confidential client chỉ introspect đúng hai provider. |
| DBA/bảo mật | UUID domain/tenant/project/cluster; `(issuer,subject)` thật của member/admin; role DB API/worker riêng không owner/superuser/BYPASSRLS. Service libpq `verify-full` riêng cho owner, backup, restore, app. Kho encrypted/WORM, thời hạn giữ, quy trình legal hold/xóa, người giữ signing key, người giữ decryption key và người duyệt restore tách nhau. Chốt mục tiêu RPO/RTO theo offering trước khi đo. |

Sao chép `environments/dev/{runtime,config}.example.json` thành `$RUNTIME_CONFIG`, `$DEV_CONFIG` ngoài Git. Dùng đúng tên hiện tại mà validator chấp nhận; không đổi remote/rename để làm cho render qua. Không điền mật khẩu, DSN hoặc private key vào JSON. Đặt `$SITE_OUT` là thư mục mới riêng, `$RUNTIME_OUT`/`$DEV_OUT` là hai thư mục con **chưa tồn tại** cho generator. Cần Python ≥3.11 + PyYAML, Helm và công cụ site được phê duyệt; kiểm `python3 -B -c 'import yaml; print(yaml.__version__)'` trước khi chạy.

```bash
set -euo pipefail; umask 077
cd "$GITOPS"
k() { kubectl --context "$DEV_CONTEXT" "$@"; }
for repo in kubeblocks-runtime kubeblocks-addons dbaas-control-plane dbaas-gitops; do
  git -C "$CHECKOUTS/$repo" rev-parse HEAD
  git -C "$CHECKOUTS/$repo" status --short -uall
done
```

**Dừng** nếu checkout nguồn đi deploy còn dirty, thiếu pin thật, đang trỏ cluster dùng chung ngoài phạm vi duyệt, thiếu phương án restore đã thử, CA không tin cậy, hoặc cần nới admission để chạy. Worktree bàn giao đang dirty có chủ đích: **Quý duyệt và phân phối source trước**; không dùng SHA baseline để giả là có WP2–WP5 trên GitLab.

Trước lần ghi đầu tiên, theo `TALOS-DEV.md` §0–1 để xác minh CA riêng cho GitLab và Harbor, exact SHA đọc được từ Argo, namespace/pull credentials, StorageClass, CNI và PSA. Nếu chưa có Argo, Platform bootstrap phiên bản được duyệt bằng tooling nội bộ và xác minh controller/repo-server; không dùng DBaaS để cài Argo. Backend chưa có image thì dùng runner được duyệt ở §0 tài liệu đó, không gán digest cho image local cũ. Tạo `$SITE_OUT` (0700), giữ evidence/inputs ngoài Git.

## 1. Runtime dev trước, không phụ thuộc IdP/backend

```bash
python3 -B scripts/dev.py "$RUNTIME_CONFIG" --output "$RUNTIME_OUT"
python3 -B scripts/check-render.py "$RUNTIME_CONFIG" "$CHECKOUTS" --kube-version "$KUBE_VERSION" --image-list "$SITE_OUT/runtime-images.txt"
bash scripts/check-cluster.sh --runtime-only
python3 -B scripts/check-harbor.py "$RUNTIME_CONFIG" --arch "$TARGET_ARCH" --authfile "$HARBOR_AUTHFILE" > "$SITE_OUT/harbor-runtime.json"
```

Theo **WP1 → Trên Talos dev** trong `docs/TALOS-DEV.md`: chạy preflight DNS/RWO, sau đó manual sync lần lượt **AppProject runtime → CRD (28 Established) → operator → addon**. Khi mượn lệnh từ §1–2 tài liệu đó, dùng `$RUNTIME_CONFIG`/`$RUNTIME_OUT` thay `$DEV_CONFIG`/`$DEV_OUT` và bỏ AppProject backend; lệnh `check-cluster.sh --runtime-only` ở trên thay kiểm full. Không autosync, prune/force/adopt. Kiểm imageID gồm init/helper, rollout và endpoint webhook nào bật, definition/component version Available. Cấp server cert riêng của smoke, public CA ConfigMap và Secret app role. Tạo `smoke.json` ở `$SMOKE_NS`, kiểm PVC/EndpointSlice, chạy `bootstrap-reader.py` rồi `probe.py … smoke --credential-secret "$READER_SECRET"` theo mục WP1. Từ cùng client path, kiểm một kết nối tốt bằng `verify-full`, rồi hai kết nối độc lập chỉ đổi trust CA hoặc hostname (cùng đích IP, dùng `hostaddr` với libpq nếu cần kiểm sai SAN); phải thất bại vì trust chain/hostname, không phải DNS hay timeout. Không chạy block smoke Foundation có `prefer`. Lưu quan sát cho bước 3:

```bash
k -n "$SMOKE_NS" get clusters.apps.kubeblocks.io/pg-platform-smoke -o json > "$SITE_OUT/smoke-observed.json"
```

**Dừng:** thiếu image/endpoint, SQL sai role hoặc TLS, mismatch generation, storage, CNI, PSA. Không xóa CRD/PVC/namespace để retry.

## 2. Identity, hai UI và broker

Trên VM dev đã duyệt, chuẩn bị image đúng digest có sẵn từ Harbor và PostgreSQL riêng (không dùng service tenant). Với `identity/compose.yaml`, điền `AK_HARBOR_REPOSITORY`, `AK_IMAGE_SHA256` (64 hex, không prefix), `AK_DB_HOST`, `AK_DB_NAME`, `AK_DB_ROLE`, `AK_PROXY_CIDR` và ba **đường dẫn** file `AK_KEY_FILE`, `AK_DB_PASSWORD_FILE`, `AK_DB_CA_FILE`. Không bật debug/token-body logging. Lấy receipt raw manifest/child đúng kiến trúc trước khi chạy: `skopeo inspect --authfile "$HARBOR_AUTHFILE" --raw "docker://$AK_IMAGE" > "$SITE_OUT/identity-manifest.json"`; `sha256sum "$SITE_OUT/identity-manifest.json"` phải bằng phần digest của `$AK_IMAGE`. Kiểm image build cụ thể, quyền volume và TLS/CA cho DB, rồi Quý mới chạy:

```bash
python3 -B identity/check-compose.py "$HARBOR" --env-file "$AK_ENV_FILE"
docker compose --env-file "$AK_ENV_FILE" -f identity/compose.yaml up -d --pull never
docker compose --env-file "$AK_ENV_FILE" -f identity/compose.yaml ps
```

Compose chỉ bind loopback sau reverse proxy HTTPS. Backup/restore riêng DB của IdP, data volume và identity key; không coi Compose dev là HA. Tạo **Portal** và **Admin** là hai client PKCE S256, callback riêng. Đặt `api.issuer` bằng issuer Portal, `api.audience` riêng, `api.oidc_ca_secret` = Secret public CA. Trong `$DEV_CONFIG` thêm cấu trúc sau vào `api` (đây là các placeholder, không phải credential):

```json
{"authentik":{"secretName":"<introspection-secret-name>","config":{"clients":{"<portal-https-issuer>":"<portal-client>","<admin-https-issuer>":"<admin-client>"},"endpoint":"<https-introspection-endpoint>","resourceClient":"<confidential-client-id>","scope":"<api-scope>"}}}
```

Backend mount duy nhất key `client-secret` từ Secret này vào API; worker không nhận nó. Kiểm discovery, JWKS, RS256, `typ=JWT`, `azp`, `iss`, `sub`, `jti`, tuổi token và **audience API**; introspection phải xác nhận cùng token, active/client/scope/sub/iss/aud/exp/jti. Không suy quyền project từ claim. Nếu build Authentik thực không phù hợp, **dừng**; không chấp nhận ID token và không fallback sang verifier nhẹ hơn. Đối chiếu `docs/architecture/wp3-token-profile.md` trong backend. Tắt debug/log raw token ở IdP, ingress, API và tracing.

Site web server phục vụ các file tĩnh từ `web/` backend, đúng MIME JS modules, trên hai origin HTTPS đã duyệt. Với mỗi origin, chỉ expose `/admin/` **hoặc** `/portal/`, cùng `/client.mjs`, `/app.mjs`, `/site.css`; đặt bản site của `config.example.json` cạnh `index.html` dưới tên `config.json`. `redirect` phải đúng origin và đường dẫn kể cả dấu `/` cuối; proxy `/v1/` cùng origin tới HTTPS API, xác minh SAN/CA upstream. Không lưu bearer vào log/cache; chặn framing, đặt `Referrer-Policy: no-referrer`, CSP chỉ cho source nội bộ và `connect-src` của issuer tương ứng. Secret manager phải tự kiểm lại người/nhóm và scope khi đổi `brokerRef` lấy credential, không coi UUID là mật khẩu.

## 3. Intent tenant, metadata và nâng cấp

Đặt `tenant_ca_configmap` trong `$DEV_CONFIG`; chọn đúng public CA của tenant. Hai profile phải cùng chart SHA, storage class, operator/smoke ns và cluster domain. Chỉ sau SQL gate ở bước 1:

```bash
python3 -B scripts/dev.py "$DEV_CONFIG" --runtime-config "$RUNTIME_CONFIG" --offering-from "$SITE_OUT/smoke-observed.json" > "$SITE_OUT/offering.json"
jq -e '."x-dbaas-tls"=="instance-v1" and (.componentSpecs|length)==1' "$SITE_OUT/offering.json"
python3 -B scripts/dev.py "$DEV_CONFIG" --output "$DEV_OUT"
python3 -B scripts/check-render.py "$DEV_CONFIG" "$CHECKOUTS" --kube-version "$KUBE_VERSION" --image-list "$SITE_OUT/full-images.txt"
python3 -B scripts/check-harbor.py "$DEV_CONFIG" --arch "$TARGET_ARCH" --authfile "$HARBOR_AUTHFILE" > "$SITE_OUT/harbor-full.json"
```

Dùng metadata PostgreSQL bên ngoài tenant workload. DBA tạo hai role login runtime và hai group **NOLOGIN** `dbaas_backup_writer`, `dbaas_restore_operator` trước `004`; login backup và login restore riêng, không owner, không thuộc nhóm còn lại. Migration chạy bằng schema owner. Service config/CA và credential qua file bảo vệ; dùng `psql -X -v ON_ERROR_STOP=1`, không command-line DSN.

- **DB mới:** xác nhận chưa có schema `dbaas`; chạy `001_foundation.sql` → `002_product_foundation.sql` → `003_catalog_access.sql` → `004_supervised_recovery.sql` từ thư mục `migrations/` backend. Ghi checksum từng file và phiên bản. Chạy **chỉ lệnh registration** trong `docs/TALOS-DEV.md` §3, với `$SITE_OUT/offering.json` làm `offering_spec` (hoặc chép bản đã kiểm đó sang `$DEV_OUT/offering.json`). Script publish revision, enroll admin và connection reader; **chưa cấp offering cho project**.
- **DB Foundation đã có dữ liệu:** không chạy lại `001` hay registration. Chặn API ghi, drain/fence mọi worker và khóa cutover; kiểm `SELECT count(*) FROM dbaas.operations WHERE lease_until > now()` bằng 0. Sao lưu, thử restore sang DB cô lập và so owner/UID/replay/audit/quota trước. Tạo temp `wp2_domain_map(tenant_id uuid PRIMARY KEY,domain_id uuid NOT NULL,domain_name text NOT NULL)` với đúng một record đã duyệt cho từng tenant. Chạy mapping và `002` trong **một** session: `psql -X -v ON_ERROR_STOP=1 -f "$MAP_SQL" -f "$BACKEND_CHECKOUT/migrations/002_product_foundation.sql"`. Chạy `003` và `004` nếu chưa áp dụng; dùng ledger/checksum chứ không phán đoán từ tên bảng. Với project cũ, DBA enroll admin/reader theo `003` và publish **mã revision mới** có `x-dbaas-tls`; không sửa revision của instance cũ. Instance legacy không tự nhận bảo đảm TLS mới.
- **Cả hai:** so lại tổng reservation với counters, ID, placements, UID/fence, operation/audit. Với mỗi project được bảo vệ, DBA chỉ định `protection_grants(project_id,principal,ability)` cho login backup và restore khác nhau (`session_user`, không chỉ `SET ROLE`). Hạn giữ phải do site phê duyệt và được storage thực thi. Mới tạo dump chưa được báo `protected` nếu chưa restore được.

**Dừng/phục hồi:** thiếu mapping, còn writer, checksum/quota/UID lệch, migration lỗi → giữ fence, đừng khởi động binary cũ trên schema mới. Nếu đã có ghi mới thì forward-fix hoặc restore **DB metadata khác** rồi đối soát workload như bước 6; `helm rollback` không hồi phục dữ liệu.

## 4. Backend rồi mới mở quyền dùng dev

Bổ sung quyền/namespace của full AppProject và watch list tenant cho **cùng** operator; review diff trước manual sync. Không tạo/install operator thứ hai, không đổi ownership smoke. `check-cluster.sh` là gate *fresh install* và sẽ từ chối CRD đã tồn tại; **không chạy lại ở đây**. Kiểm owner/SHAs của ba App hiện tại, namespace và đúng type pull Secret trước khi sync backend. Tạo riêng DB Secret API/worker (`dsn`, `ca.crt` nếu dùng private CA), Secret TLS và OIDC CA/credential theo §3 `TALOS-DEV.md`; dùng cấu hình Authentik §2 ở trên thay profile token Foundation. Kiểm SA của worker: get/create tenant `clusters` trong đúng project, không đọc Secret, patch/delete hay ghi project khác. Sync backend sau khi metadata/PKI sẵn sàng, theo §2 (review manifests) và §3 (rollout). Không cấp quyền khách nếu token âm, isolation hoặc chứng thư chưa được kiểm.

```bash
for ns in "$PROJECT_NS" "$BACKEND_NS"; do
  k get ns "$ns" -o name
  test "$(k -n "$ns" get secret "$PULL_SECRET" -o jsonpath='{.type}')" = kubernetes.io/dockerconfigjson
done
# Sau manual sync, xác minh API qua route/SAN đã approved:
for part in api worker; do
  k -n "$BACKEND_NS" rollout status "deployment/dbaas-talos-dev-backend-$part" --timeout=300s
done
curl --fail --silent --show-error --cacert "$API_CA" "$API_URL/readyz"
```

### 4.1 Portal/Auth: grant, quyền và replay

1. Đăng nhập Admin, `PUT /v1/projects/{project}/offerings/{code}` → 204. Retry không thêm audit thứ hai; sai client, nonadmin hoặc project khác → 404. Portal `GET …/offerings` chỉ thấy grant của mình. Kiểm ID token/sai aud → 401, user đúng issuer nhưng ngoài project → 404, ngắt IdP → request được bảo vệ bị từ chối. Không ghi lại token.
2. Portal tạo một instance tổng hợp, giữ `Idempotency-Key`; retry cùng payload → cùng operation và instance. Lấy `instanceId` ngay từ HTTP 202; **PKI phải cấp** Secret `db-<instanceId>-tls` đúng project namespace trước khi chờ Ready, với SAN `db-<instanceId>-postgresql-postgresql.<project_ns>.svc.<cluster_domain>` và chain đúng. Nếu thiếu tự động hóa, DBA/PKI tạo riêng cho từng DB; không dùng khóa smoke hay wildcard chung. Không dùng một smoke command chờ provisioning xong trước khi cấp cert.
### 4.2 Runtime tenant PostgreSQL/TLS

`CLUSTER=db-$INSTANCE_ID`; `bash scripts/check-database.sh "$PROJECT_NS" "$CLUSTER"`. So generation, PVC, ready EndpointSlice, OCI child/config digest với Harbor. Dùng `scripts/bootstrap-reader.py` và `scripts/probe.py … tenant` (§4 TALOS-DEV) với app Secret riêng và CA public; phải `SELECT 1` bằng `dbaas_dev_reader` không đặc quyền và `verify-full`. Kiểm sai hostname/CA bị từ chối theo §1; thử kết nối từ namespace không được phép (không mang credential), phải bị chặn. **Không coi `operator_ready` là SQL dùng được.**

### 4.3 Portal: mở descriptor sau gate SQL

Kiểm secret manager ACL, tạo mã broker/CA riêng; chạy `scripts/attest-connection.sql` bằng schema owner sau kiểm UID và SQL/TLS. Biến `-v`: `project_id,instance_id,placement_id,remote_uid,verified_hostname,verified_port,broker_ref,ca_ref`. Chưa có attestation → 409 cho reader; không có quyền → 404. Descriptor không chứa mật khẩu. Thử Portal lấy descriptor, broker cấp đúng app role, rotate và kiểm credential cũ bị thu hồi. Kiểm audit `enable_offering`, `attest_connection`, `read_connection`. Chứng minh client SQL nối thẳng DB, không qua UI/API. Lưu status HTTP, operation/instance ID và audit ID đã lọc, không lưu HAR/token.

## 5. Backup logic và restore sang ID mới

Quy trình DBA có giám sát, **không tự lập lịch/xóa backup**. Trên scratch mã hóa quyền 0700, với `umask 077`, không `set -x`. Tách riêng tài khoản storage/PG backup, người ký manifest, người duyệt, người phục hồi và escrow. Key công khai để encrypt là cert RSA; signer/verify dùng Ed25519. Khóa giải mã phải phục hồi được từ escrow độc lập, không đi cùng archive. Mount key qua secret manager/HSM phù hợp, không xuất private key vào log/artifact. Dùng retention/object-lock, replication và cảnh báo theo policy site; không prune tự động từ script.

```bash
# DBA: app service nguồn đã xác minh đúng instance và TLS. Custom dump là plaintext nhạy cảm.
PGSERVICE="$SOURCE_SERVICE" pg_dump -Fc -f "$SECURE_TMP/source.dump"
python3 "$BACKEND_CHECKOUT/ops/recovery.py" seal "$SECURE_TMP/source.dump" "$NEW_BUNDLE" "$RECIPIENT_CERT" "$BACKUP_SIGN_KEY" "$PROJECT_ID" "$SOURCE_ID" "$BACKUP_ID"
sha256sum "$NEW_BUNDLE/manifest.json"
```

Backup login đăng ký **hash của manifest**, không phải hash dump: `SELECT dbaas.register_backup(:'backup_id',:'source_id',:'manifest_hash',:'retain_until'::timestamptz);` trên metadata. Chỉ coi bản backup khả dụng sau khi đã copy tới storage độc lập và đọc lại đủ manifest/sig/ciphertext. Trong rehearsal, tạo/lưu marker tổng hợp A trước dump; sau khi `pg_dump` trả thành công, ghi marker B rồi mới cách ly nguồn sandbox. Bảo vệ/xóa scratch theo policy. Restore: phê duyệt một **instance mới**, cùng project/revision, metadata ghi nhận CREATE sau thời điểm backup; không cấp descriptor hoặc traffic. Semantic fence áp dụng sau khi provision target/PKI: không cho API/worker thay đổi target, hoặc ứng dụng ngoài luồng ghi DB, trong lúc restore. PKI/xác minh endpoint target độc lập; tuyệt đối không đưa source service vào lệnh restore. Chuẩn bị **database trống mới từ template0**, mapping role đặc quyền tối thiểu và chỉ cấp login DBA restore; nếu archive đòi extension/owner/quyền chưa duyệt, dừng.

```bash
# Chạy bằng login restore riêng. File SQL do site chuẩn bị chỉ gồm câu SELECT bên ngay dưới.
# SELECT dbaas.authorize_restore(:'backup_id', :'target_id'); -- kết quả: TICKET_ID, lưu vào nhật ký vụ việc.
# SELECT row_to_json(x) FROM dbaas.restore_plan(:'ticket_id') x; -- đúng 1 dòng, trực tiếp từ metadata.
PGSERVICE="$META_RESTORE_SERVICE" psql -XAtq -v ON_ERROR_STOP=1 -v ticket_id="$TICKET_ID" -f "$READ_PLAN_SQL" > "$SECURE_TMP/plan.json"
python3 "$BACKEND_CHECKOUT/ops/open-ticket.py" "$SECURE_TMP/plan.json" "$RESTORED_BUNDLE" "$SECURE_TMP/restore.dump" "$ESCROW_KEY" "$BACKUP_VERIFY_KEY"
PGSERVICE="$TARGET_SERVICE" psql -X -v ON_ERROR_STOP=1 -v target_db="$NEW_DB_NAME" -v restore_role="$TARGET_RESTORE_ROLE" -f "$BACKEND_CHECKOUT/ops/empty-target.sql"
PGSERVICE="$TARGET_SERVICE" pg_restore --single-transaction --exit-on-error --no-owner -d "service=$TARGET_SERVICE" "$SECURE_TMP/restore.dump"
```

Plan phải đến từ login được cấp qua metadata, không lấy từ bucket cùng bundle. Đối soát source ≠ target và target endpoint/UUID/database **trên thực tế**, không chỉ tên service; script offline không thể thay chứng thực này. Giữ fence từ preflight tới `pg_restore`, cấm `--clean`, `--create` hoặc restore thẳng production. Kiểm hash, role/ownership; tạo `$MARKER_ASSERT_SQL` chỉ chứa truy vấn read-only lên đúng bảng/marker rehearsal, fail nếu không thấy A hoặc thấy B, kiểm cả `current_user`, `current_database()` và `pg_stat_ssl` cho session hiện tại. Chạy bằng app role, qua TLS tới DB mới (cấp quyền đọc marker theo policy, không cấp owner):

```bash
PGSERVICE="$TARGET_APP_SERVICE" psql -X -v ON_ERROR_STOP=1 -f "$MARKER_ASSERT_SQL" > "$SITE_OUT/restore-app-marker.txt"
```

Thử sai key, tenant khác và restore đè source phải bị chặn. Chỉ cách ly nguồn sandbox, không tắt nguồn sản xuất. Chỉ mở traffic sau đối soát đủ; không đạt thì giữ target cô lập và giữ nguyên source/archive. Không cấp lại ticket tùy tiện sau lỗi mơ hồ. RPO là khoảng từ điểm khôi phục thực tới thời điểm mất, RTO đến khi app đọc marker thành công; ghi thời gian thật, dữ liệu mất, volume và tải, không dùng số local làm SLA.

## 6. Mất metadata, nâng cấp và cảnh báo

Fence mọi API/worker kể cả writer ngoài Talos, đóng traffic điều khiển, **không xóa DB đang chạy**. Lấy bản metadata độc lập đã ký; khôi phục vào metadata DB trống **khác**, dựng sẵn đúng login/group/owner schema và ACL. Không dùng `--no-acl` để che lỗi. Restore lại CA, Secret và mapping broker bằng quy trình escrow riêng. Mỗi cluster đã xác minh độc lập (identity/context và inventory site), so toàn bộ project namespaces trong phạm vi. Thu chỉ ID/UID/name/namespace, không dump Secret:

```bash
PGSERVICE="$RESTORED_META_READ" psql -XAtq -v ON_ERROR_STOP=1 -v cluster_id="$CLUSTER_ID" -f "$BACKEND_CHECKOUT/ops/placement-inventory.sql" > "$SITE_OUT/placements.json"
k get clusters.apps.kubeblocks.io -A -l dbaas.platform/instance -o json | jq '{items:[.items[]|{apiVersion,kind,metadata:(.metadata|{uid,name,namespace,labels,deletionTimestamp})}]}' > "$SITE_OUT/observed.json"
python3 "$BACKEND_CHECKOUT/ops/compare-inventory.py" "$SITE_OUT/placements.json" "$SITE_OUT/observed.json"
```

Ngoài phép so tuple: kiểm owner độc lập cho object mất nhãn/không nhãn, revision/spec, audit, counters, operation/lease chưa ngã ngũ, replay và workload mới hơn snapshot. Có drift/missing/extra/UID chưa biết → giữ fence, không tạo lại Cluster. Nếu khớp, vận hành cô lập một worker **chỉ có GET theo RBAC**, không CREATE/PATCH/DELETE, chỉ sau khi xác minh không có CREATE đang chờ; cấp API quyền quan sát/reconcile cho scope thử. `POST …/instances/{id}/reconcile` phải đọc đúng UID, không tạo object khác; kiểm audit, lượng object và SQL app trước/sau. Chỉ trả quyền provision sau khi DBA/Platform ký. Không chạy song song hai metadata writer.

Chạy `ops/protection-health.sql` qua monitor có quyền đọc hạn chế với `-v max_backup_age_seconds="$MAX_AGE"` (>0 theo policy). Báo on-call khi số `blocked`, `expiredLeases`, `unprotected` >0, probe lỗi hoặc không có mẫu. Site phải gắn paging, thử nhận/cancel alert và kiểm storage thực (đúng hash, retention, escrow, drill gần nhất); zero count không chứng minh restore được. Với upgrade: sao lưu/restore rehearsal, xác minh CRD `storedVersions`, conversion/webhook, admission, hook đã tắt và thay đổi retention; chạy trên staging với marker trước/sau. Dừng nếu cần downgrade format DB/CRD; rollback workload chỉ khi schema/format tương thích đã được chứng minh.

## 7. Candidate, staging và promotion không build lại

Chỉ sau phê duyệt riêng trên bốn checkout sạch đúng SHA thực. `$AK_IMAGE` là `harbor/repository@sha256:…`. Không cung cấp trị thật vào repo này. Release output mới và ngoài Git, không chứa secret. Không dùng BOM `mode: review` để promote.

```bash
cd "$GITOPS"
python3 -B release/assemble.py "$DEV_CONFIG" "$CHECKOUTS" "$BUNDLE" --kube-version "$KUBE_VERSION" --identity-image "$AK_IMAGE" --delivery-sha "$DELIVERY_SHA"
# Người ký release; site có thể thực hiện thao tác ký tương đương bằng HSM.
openssl pkeyutl -sign -rawin -inkey "$RELEASE_SIGN_KEY" -in "$BUNDLE/bom.json" -out "$BUNDLE/bom.sig"
python3 -B release/qualify.py "$BUNDLE" "$TRUSTED_RELEASE_PUB"
```

BOM phân biệt digest Helm OCI manifest, digest layer `.tgz`, SHA CRD/migrations, Git pin và image manifest. Packager không tải chart dependency; `rendered/` là render cụ thể đã khóa image. `inputs/` và BOM ghi thứ tự values, release/namespace, Helm/Kubernetes/capabilities; thêm `--api-version` lặp lại nếu site dùng capabilities bổ sung. `inspection/operator-helm-upgrade-hooks.json` chỉ để review: Job `pre-upgrade` xuất hiện khi render có `--is-upgrade`, không thuộc manifest Argo của profile này. Nếu upgrade thực cần hook, dừng tới khi có Job/check tương đương với RBAC/thứ tự được duyệt; không chuyển owner sang Helm CLI.

Khi được duyệt, copy **OCI layout nguyên byte**, không `helm push` lại `.tgz` để tạo manifest mới. Dùng repository cha riêng theo candidate/channel nếu cần giữ chart name/version mà không đè tag; tuyệt đối không ghi đè tag cũ. Đọc ngược raw manifest bằng client OCI được site duyệt (ví dụ `skopeo inspect --raw docker://…` nếu bản đó đọc được Helm artifact), so digest BOM. Tải payload chart theo digest qua Helm/OCI client đã duyệt, `sha256sum` so `layer`. Không thấy đúng hai digest → dừng. Staging lấy đúng bytes; Argo/repo-server cần cơ chế OCI/post-render được site phê duyệt để dùng `release/pin_images.py` với `images.lock.json` (hoặc review manifest đã ký từ đúng bytes); so với `rendered/` trước sync. Không dùng dev source App song song, không mặc định Argo phiên bản site hỗ trợ digest/plugin. Nếu đổi values site, review/attest diff và chứng minh trên staging; không thay chart/image bytes khi promote. So digest manifest/child/config và imageID theo architecture; ngăn egress/fallback, thử từ cache trống. Bundle **không chứa image layers**; mirror riêng backend, runtime/addon, client/tools và Authentik, kèm CA/trust/receipt. `unshare -n` lúc package không chứng minh import air-gap.

Staging phải lưu evidence cho `GATES` trong `release/qualify.py`: install từ mirror sạch, upgrade/failure recovery, isolation, SQL/TLS, restore/key loss, metadata re-adoption, capacity, on-call/rollback, license/notice, supply chain, Harbor read-back, identity, air-gap và retention. Thu SBOM, provenance, signature verification, scan/policy, đánh giá quyền phân phối, registry receipt **cho từng digest image/chart**. Đọc license thực tế của operator/addon, các phụ thuộc, Authentik, image; repo public không phải phê duyệt phân phối.

Người duyệt staging giữ key độc lập. `record.json`: `inventorySHA256` = SHA256 raw `bom.json`, `environment=staging`, `site`, `approvedBy`, `gates`, `artifacts`. Mỗi gate là `{status,report,sha256}`: report JSON riêng có `gate,status,inventorySHA256,site,evidenceId,owner,observedAt`. `artifacts["sha256:…"][kind]` = `{report,sha256}` với `kind` trong `sbom,provenance,signatureVerification,policyScan,licenseReview,registryReceipt`; report có `subject,kind,result,verifier,policyRef,artifactPath,artifactSHA256` và file chứng minh gốc đã lọc. Path tương đối với thư mục record, không symlink. Ký bytes cuối thành `record.json.sig`. Máy kiểm hash và chữ ký, **không tự kết luận nội dung report đúng**; người duyệt phải xem raw evidence trước ký.

```bash
python3 -B release/qualify.py "$BUNDLE" "$TRUSTED_RELEASE_PUB" --staging-record "$RECORD_DIR/record.json" --staging-public-key "$TRUSTED_STAGING_PUB"
```

**Không promote** nếu thiếu bất cứ gate bắt buộc nào, sai digest, target staging không cùng bytes, chưa rõ quyền phân phối, hoặc chưa có phê duyệt. Khi đủ, copy đúng digest, verify lại với khóa độc lập sau copy; giữ BOM trước và điểm restore. Không build/package lại ở production. Tài liệu này không phải lệnh tự phát hành.
