# Experimental K3s/CRI image-ID compatibility patch

This directory preserves a **lab-only experiment**, not an operator release or
an instruction to deploy it. The patch targets KubeBlocks runtime commit
`1bfc94f699dc73697f207206e020aa9e620774ee`, file
`pkg/controller/instanceset/instance_util.go` (Git blob
`5bdb2ae649e02a54e0687fb2c9abeb75667f8562`). Do not assume it applies to another
revision.

Some CRI implementations report a raw image *configuration* digest in
`status.image` even when the PodSpec pins a manifest digest. In that specific
case the candidate checks the repository and pinned manifest digest in
`imageID`; it rejects missing IDs, wrong digests or repositories, and unpinned
images. It does not loosen the normal comparison for other status formats.

The `.go.txt` files are QA-only overlay inputs: one exposes the internal matcher
for a test, the other contains the seven regression cases. They are not shipped
runtime files. An isolated lab test against the pinned checkout and a single-node
K3s smoke previously passed those seven cases and converged one PostgreSQL
Cluster. This is not proof for OCI index/child digest variants, upgrades, all CRI
implementations, the complete upstream test suite or production suitability.

Apply only to an isolated copy of the exact source after independent review. The
patch uses zero context, so use `git apply --unidiff-zero --check` before
`git apply --unidiff-zero`; verify the pinned source blob first. Run the QA and
upstream tests before building a pinned
image. This artifact does not update the operator repository, change the GitOps
release image, install anything, or approve DBaaS deployment. Preserve existing
PVCs and do not promote this experiment as a product release.
