# DBaaS GitOps

Thiết lập dev để kiểm Control Plane theo chart nguồn; **không tự động đồng bộ staging hoặc production**. Đây là mẫu triển khai, không phải hồ sơ cài đặt đã nghiệm thu.

1. Platform tạo các namespace dev đã duyệt, baseline NetworkPolicy/admission, metadata DB và Secrets đúng theo hướng dẫn Control Plane. Xác nhận tài khoản phục vụ Argo có quyền cần thiết tại hai namespace dev, không chỉ dựa vào hạn chế AppProject.
2. Cài và kiểm CRD → operator → addon đã được duyệt bằng chart nguồn đã pin ở các repo runtime/addons, hoặc dùng runtime dev đã nghiệm thu. Chuẩn bị biểu đồ phụ thuộc addon trong ref render (ví dụ `kblib`) và chỉ định rõ image nội bộ. Đây là bước riêng với quyền cài CRD; không cấp cho AppProject của Control Plane. Chưa có Application runtime/addon đã được nghiệm thu trong repo này.
3. Chuẩn bị checkout cục bộ từ `argocd/projects/dev.yaml.example` và `environments/dev/control-plane.yaml.example`. Kiểm namespace Argo và điểm đến, đăng ký repo private với quyền đọc, điền Git SHA, digest image Harbor, IdP, tên Secret và cluster ID. Giá trị `REPLACE_*` và `*.invalid` không phải cấu hình chạy. Chạy render/dry-run và chỉ đồng bộ thủ công vào cụm dev được cấp quyền. Kiểm namespace/ServiceAccount thực trên hai Deployment và quyền `get/create` của worker; Argo không quản lý `Cluster` tenant.

Staging và production phải dùng bộ OCI chart/image đã được kiểm thử và phát hành cùng manifest khóa phiên bản có chữ ký. Chưa có bộ như vậy. Không cài mẫu dev vào production. Không đưa kubeconfig, token hoặc giá trị Secret vào Git.
