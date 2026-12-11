# Object storage

Tầng dưới cùng của lakehouse. Lý do chọn SeaweedFS và chế độ chỉ phục vụ S3: xem
[ADR 0001](../adr/0001-object-storage-seaweedfs-s3-only.md).

## Thành phần

```
Spark / Trino / Flink / DuckDB
        │ S3 API (SigV4)
        ▼
  weed s3  (:8333)  ── cổng duy nhất dành cho client
        │ gRPC                         │ đọc/ghi chunk (có JWT)
        ▼                              ▼
  weed filer (chỉ gRPC) ──► Postgres   weed volume ◄──► weed master (Raft)
```

| Service | Cổng | Ai được truy cập |
|---|---|---|
| `s3` | 8333 | Client, qua load balancer |
| `filer` | 18888 (gRPC) | Chỉ `s3` và `weed shell` |
| `master` | 9333, 19333 | Chỉ các node SeaweedFS và `weed shell` |
| `volume` | 8080, 18080 | Chỉ `s3`, `filer`, `master` |
| Postgres | 5432 | Chỉ `filer` |

Trên Kubernetes, giới hạn bằng NetworkPolicy theo đúng bảng trên. JWT chỉ bảo vệ
việc đọc/ghi dữ liệu trên volume server; không dựa vào nó để bảo vệ API quản trị
của master hay gRPC của filer. Giới hạn mạng (và mTLS cho gRPC) là bắt buộc.

## Bucket

| Bucket | Nội dung | Lifecycle |
|---|---|---|
| `lake-landing` | File thô nhận về | Hết hạn sau 90 ngày |
| `lake-warehouse` | Bảng Iceberg (namespace bronze/silver/gold) | Không có. Iceberg tự quản lý file |
| `lake-scratch` | File tạm của Spark | Hết hạn sau 7 ngày |
| `platform-logs` | Log Airflow, event log Spark | Hết hạn sau 30 ngày |

Mọi bucket đều có rule huỷ multipart upload bỏ dở sau 1 ngày (trừ `lake-warehouse`).
Bucket được tạo bằng `local/scripts/init_buckets.py`, chỉ dùng S3 API.

## Identity

| Identity | Quyền |
|---|---|
| `platform-admin` | Toàn quyền, chỉ dùng cho vận hành |
| `lake-engine` | Đọc/ghi `lake-warehouse` và `lake-scratch`, chỉ đọc `lake-landing` |

Khi có catalog (Polaris/Lakekeeper), engine sẽ không giữ key cố định mà nhận
credential tạm thời do catalog cấp.

## Cấu hình quan trọng

- Postgres khởi tạo với `--locale=C`: collation theo byte là thứ tự mà S3 ListObjects
  phải trả về. Collation theo locale khiến filer phải sort chậm bằng `COLLATE "C"`.
- Filer `-disableHttp`: cổng 8888 vẫn mở nhưng trả 404 cho mọi request file.
- `-port.iceberg=0 -port.lance=0` trên `weed s3`: tắt catalog tích hợp.
- JWT key phải giống nhau trên master, volume, filer, s3.

## Chạy và kiểm tra ở máy local

```bash
make up      # khởi động stack và tạo bucket
make test    # test tương thích S3 + test chống đi vòng qua gateway
make shell   # weed shell
make clean   # xoá toàn bộ dữ liệu
```

Endpoint: `http://127.0.0.1:8333`, path-style, region `us-east-1`.

## Việc tiếp theo

1. Helm values cho Kubernetes (`deploy/`): 3 master, nhiều volume server theo disk
   type (SSD/HDD), nhiều filer và s3, NetworkPolicy.
2. TLS cho S3 và mTLS cho gRPC nội bộ.
3. Erasure coding cho dữ liệu ấm, `volume.tier.upload` cho dữ liệu lạnh.
4. Giám sát: Prometheus + Grafana (dung lượng, độ trễ p99, tỷ lệ rác của volume).
5. Gateway S3-native (`services/objectstore`), dùng cùng bộ test này làm tiêu chí.
