# DBaaS GitOps — Talos dev

- [Runbook bàn giao WP5: bootstrap → live evidence → staging](docs/OWNER-RUNBOOK.md)
- [Chi tiết Talos dev → PostgreSQL → API → SQL](docs/TALOS-DEV.md)
- [Upgrade và OCI promotion checklist](docs/RELEASE.md)
- **WP1 runtime độc lập:** dùng `environments/dev/runtime.example.json` và mục **WP1** trong runbook. Chỉ CRD, operator, PostgreSQL addon và smoke riêng; không yêu cầu backend, IdP hay metadata DB.
- **Profile đầy đủ** `environments/dev/config.example.json`: copy ra ngoài Git và điền dữ liệu môi trường. `scripts/dev.py` tạo hai AppProject, bốn Application manual-sync và một smoke Cluster **không do Argo quản lý**. Các mẫu `.yaml.example` là lịch sử Foundation 01; không dùng đồng thời.
- Dev dùng chart từ source GitLab và image Harbor, không package trước. Chưa nghiệm thu runtime.
