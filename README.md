# Mạng luân chuyển cán bộ Việt Nam

Đồ thị Neo4j mô tả nhiệm kỳ, kế nhiệm, đồng nhiệm kỳ, chuyển công tác và các quan hệ tổ chức, nhân sự của cơ quan Đảng và Nhà nước. Bản nộp có 2.028 nút thực thể tham gia quan hệ và 65.711 cạnh thuộc 10 loại. Bảy nút ngữ cảnh đoạn trích được lưu riêng. Có 13 lượt chuyển trên 13 cặp cơ quan có hướng và 11 cán bộ phân biệt. Kiểm chứng xác nhận 141 trong 148 cạnh mẫu. Tỷ lệ cạnh đúng ước tính có trọng số là 98,94%.

## Kiểm tra tệp kết quả

- `data/frozen/graph-counts.json` có số nút và số cạnh theo loại.
- `data/frozen/graph-edges.json.gz` có toàn bộ cạnh, hai đầu mút, hướng, thuộc tính và bằng chứng. Giải nén bằng `gzip -dc data/frozen/graph-edges.json.gz > graph-edges.json`.
- `data/dot-thu-thap/report/cypher.json` có lượt theo cặp có hướng, lượt theo năm và từng lượt kèm bằng chứng.
- `data/dot-thu-thap/accuracy/` có mẫu, nhận định từng cạnh và kết quả tổng hợp.

Từ thư mục gốc, kiểm tra mã băm với `sha256sum -c SHA256SUMS`. Mã băm của tệp cạnh sau giải nén là `cbd02342c66a81fe9d4f6e84ff870c466fe40a8f6f8fd58c9b2453b8258fbdbf`.

## Dựng lại với Neo4j

Cần Python từ 3.11, `uv` và một cơ sở dữ liệu Neo4j riêng cho bài tập. Bản đồ thị dùng Neo4j Community 2026.10.2. Nếu Neo4j báo `MemoryPoolOutOfMemoryError` trong lúc nạp cạnh, kiểm tra dung lượng bộ nhớ heap và giới hạn bộ nhớ giao dịch. Đặt `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD` và `NEO4J_DATABASE` theo kết nối có quyền tạo ràng buộc và ghi dữ liệu. Lệnh dựng lại dùng các phiên bản Wikipedia đã lưu và chạy không cần gọi Wikipedia.

```sh
uv sync --locked
snapshot=$(uv run python -m giu_chuc rebuild data/frozen/collection.json data/frozen/review.json)
test "$snapshot" = 574973273e89df1612a537a778ec2c502b27293addd3a180aea7498cb3dc3118
uv run python -m giu_chuc graph-counts "$snapshot" | cmp - data/frozen/graph-counts.json
uv run python -m giu_chuc graph-edges "$snapshot" | sha256sum
```

Khi chạy truy vấn trong `giu_chuc/`, truyền `$snapshot` theo mã trên. Với `transfer_yearly_counts.cypher`, đặt hai mã cơ quan thành `null` để lấy toàn bộ lượt. Với `transfers.cypher`, truyền mã cán bộ hoặc cả hai mã cơ quan. `local_history.cypher` tra giai đoạn công tác ở cơ sở theo mã cán bộ. Bản nộp không có giai đoạn đã duyệt trong thuộc tính này.

## Tính lại kết quả kiểm chứng

```sh
uv run python -m giu_chuc accuracy-report \
  data/dot-thu-thap/accuracy/sample.json \
  data/dot-thu-thap/accuracy/verdicts.json \
  | cmp - data/dot-thu-thap/accuracy/report.json
```

Để chọn lại mẫu, dùng Python 3.14.9, `graph-edges.json` sau giải nén, `data/frozen/graph-counts.json` và lệnh `accuracy-sample` với `--seed 11426040680962697720` cùng `--edges-sha256` bằng mã băm tệp cạnh sau giải nén. Có thể chạy bộ kiểm thử bằng `uv run python -m unittest discover -s tests -v`. Các ca Neo4j cần `NEO4J_TEST_URI`. Ca so sánh hai bản dựng cần thêm `NEO4J_REPLAY_URI`. Dùng cơ sở dữ liệu kiểm thử riêng cho hai biến này.

## Nguồn dữ liệu

Văn bản nguồn thuộc Wikipedia tiếng Việt và các tác giả đóng góp, được phân phối theo [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). Dữ liệu giữ mã trang, mã phiên bản, đoạn trích và liên kết phiên bản để tra văn bản cùng lịch sử tác giả. Đồ án chuẩn hóa dữ liệu, chọn đoạn trích và tạo các bản ghi quan hệ. Giấy phép nêu ở đây áp dụng cho văn bản nguồn.
