# DBaaS GitOps — Talos dev

- [Runbook Talos dev → PostgreSQL → API → SQL](docs/TALOS-DEV.md)
- [Upgrade và OCI promotion checklist](docs/RELEASE.md)
- `environments/dev/config.example.json`: copy ra ngoài Git và điền dữ liệu môi trường. `scripts/dev.py` tạo hai AppProject, bốn Application manual-sync và một smoke Cluster **không do Argo quản lý**. Các mẫu `.yaml.example` là lịch sử Foundation 01; không dùng đồng thời.
- Dev dùng chart từ source GitLab và image Harbor, không package trước. Chưa nghiệm thu runtime.
