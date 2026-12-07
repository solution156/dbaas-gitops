# Upgrade and promotion checklist (not executed on site)

Quy trình theo thứ tự và cổng staging hiện tại: `docs/OWNER-RUNBOOK.md` §7. `release/assemble.py` chạy offline; không publish hay thay quyền phân phối.

## Local review inputs (DB-07, not a deployment)

`assemble.py --review --review-inputs /path/to/manifest.json` accepts an
explicit review manifest beside its artifact files. Without this option the
legacy WP5 static payload is unchanged. `--review-inputs` is rejected outside
review mode; review bundles are not promotable by the staging gate.

The JSON schema is `dbaas-review-inputs/v1`: `catalog` has a 40-character
`commit`, `revision`, artifact `path`, and `sha256`; each of `api` and `worker` has `version`, `commit`,
`patchSha256`, relative `path` and artifact `sha256`; each of `portal` and
`admin` has `version`, `commit`, `patchSha256`, relative `directory` and a
`files` mapping of every relative file name to SHA-256, plus `notices` entries
`ATTRIBUTION.md` and `LICENSE.upstream`, each with `path` and `sha256`. Paths
are relative to the manifest directory. There is no implicit checkout, preview, or image
fallback. Supply explicit versions and hashes from the reviewed producers.

The assembler checks hashes, the Linux amd64 ELF header, expected Go package path
markers (a swap check, not proof of provenance), complete UI inventory,
the HTML entrypoint and referenced HTML/CSS assets before writing review bytes
to `backend/bin/{api,worker}`, `backend/web/{portal,admin}` and
`backend/notices/{portal,admin}` and `catalog/revision.json`. It records the
input identities in `bom.json`; a claimed source revision is not proof that a
binary was built from it. Validate provenance and licenses separately. The
rendered backend image remains unresolved in review mode: including binaries
and UI in this bundle does **not** replace the deployed image or establish a
cutover. Runtime tests must execute the packaged bytes explicitly.

1. Choose a version intentionally; open upgrade branches against the current reviewed Git pins in each owner repo. Keep the original charts/CRD import and local changes as separate commits. Compare sha256, source/tag/commit, vendored dependency bytes and package metadata with the new approved release. Review every local patch in `docs/talos-dev-upstream.md` of the owning repo; drop patches superseded upstream.
2. Review CRD storage/served versions, storedVersions/conversion dependency, scale/restore semantics, addon changes, operator RBAC/watch scope, hook side effects, image architectures/digests and scans. Render clean Git offline. Re-evaluate `FailOnSharedResource`, pure SSA and namespaces on the actual Argo version. An upgrade that needs the upstream Helm pre-upgrade lifecycle requires a reviewed, explicit Argo-compatible Job/runbook step with equivalent RBAC and ordering, or remains blocked. Don't switch Argo resources over to Helm CLI. Don't downgrade a stored CRD version or data format as rollback.
3. Exercise both fresh-install **and** upgrade from the existing dev revision with synthetic data, SQL before/after, version/role/policy checks, metadata rollback or forward fix and proof of backup/restore using an approved harness before opening that capability. Use the Talos dev gates; document migration and operator/addon ownership. Stop on drift, integrity, isolation, or restore failures.
4. Only after explicit approval, run `release/assemble.py` on those exact clean Git SHAs. Do not use a raw `helm package` output or re-push the `.tgz`: the packager normalizes archive metadata, keeps vendored dependencies, and compares source-vs-package render in both modes before locking image refs. Preserve the OCI layout, separate CRD asset, values and signed BOM. Chart manifest and chart content layer have separate digests. No OCI packages published by the dev job.
5. Stage the signed inventory + OCI chart artifacts in the approved internal registry only with authorization. Deploy exactly that candidate to staging, using the actual Argo version's OCI source/pin support and verifying the resolved digest (immutable tag plus digest check if direct digest is unavailable). Check install/upgrade/migrate/restore/SQL and isolation using the actual artifact set. Record gates and exceptions with scope/expiry. **Production promotes the same bytes, not a rebuild or repackage**; verify digest and signature after any copy, retain prior reviewed inventory and rollback/restore instructions. Environment-specific values are reviewed separately; never embed credentials.
