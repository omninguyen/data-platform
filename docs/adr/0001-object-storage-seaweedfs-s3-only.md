# ADR 0001: Object storage dùng SeaweedFS ở chế độ chỉ phục vụ S3

- Trạng thái: Đã chấp nhận
- Ngày: 2026-12-11

## Bối cảnh

Lakehouse cần một tầng object storage mã nguồn mở, tương thích S3, có strong
consistency và tự vận hành được. Các engine (Spark, Trino, Flink) chỉ nói
chuyện với storage qua S3 API; bảng được quản lý bởi Iceberg qua một catalog
bên ngoài.

Các lựa chọn đã cân nhắc:

| Lựa chọn | Lý do không chọn / chọn |
|---|---|
| MinIO | Repo mã nguồn mở đã ngừng bảo trì (2026), giấy phép AGPL |
| Ceph RGW | Đầy đủ nhất nhưng vận hành nặng so với quy mô hiện tại |
| Garage | AGPL, thiếu một số tính năng S3 nâng cao |
| RustFS | Apache 2.0, triển vọng nhưng còn ở giai đoạn 1.0.x preview |
| **SeaweedFS** | Apache 2.0, Go, volume server ổn định, có EC và tiering |

## Quyết định

1. Dùng SeaweedFS, nhưng **chỉ phục vụ S3**: chạy `master`, `volume`, `filer`, `s3`.
   Không chạy `mount`, `webdav`, `sftp`, `iam` riêng, `mq`.
2. Filer là kho metadata nội bộ của S3: chạy với `-disableHttp`, store là
   Postgres (collation `C`) để chạy nhiều filer và list theo đúng thứ tự byte.
3. Bật JWT (`jwt.signing`, `jwt.signing.read`) để không ai đọc/ghi thẳng volume
   server mà không đi qua S3 gateway.
4. Tắt Iceberg REST catalog và Lance endpoint tích hợp của `weed s3`
   (`-port.iceberg=0 -port.lance=0`). Catalog là một service riêng
   (Polaris hoặc Lakekeeper), độc lập với tầng storage.
5. Bộ test `tests/objectstore` chỉ dùng S3 API và là tiêu chí chấp nhận cho mọi
   backend storage.

## Hệ quả

- Hạn chế đã biết (được test ghi nhận ở dạng `xfail`): filer lưu key dạng cây thư
  mục, nên key có `//` bị gộp khi list (`a//b` thành `a/b`). Iceberg, Spark và
  Trino không tạo ra key như vậy, nên chấp nhận được ở giai đoạn này.
- Hướng dài hạn: thay filer và `weed s3` bằng một gateway S3-native với metadata
  phẳng, giữ nguyên master và volume. Khi chuyển chỉ cần di chuyển metadata
  (giữ nguyên fid), không phải copy dữ liệu. Gateway mới phải qua cùng bộ test
  này, kể cả các test hiện đang `xfail`.
