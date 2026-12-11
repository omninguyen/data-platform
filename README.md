# data-platform

Nền tảng data lakehouse mã nguồn mở: object storage tương thích S3, Apache Iceberg,
catalog Iceberg REST và các engine Spark, Trino, Flink.

Hiện đã có: **tầng object storage** (SeaweedFS ở chế độ chỉ phục vụ S3) chạy được ở
máy local, kèm bộ test tương thích S3.

## Bắt đầu nhanh

Cần Docker (có Compose), `make` và [uv](https://docs.astral.sh/uv/).

```bash
make up
```

```bash
make test
```

S3 endpoint: `http://127.0.0.1:8333`, access key `local-admin`, secret key
`local-admin-secret-DEV-ONLY` (chỉ dùng ở máy local).

```bash
AWS_ACCESS_KEY_ID=local-admin AWS_SECRET_ACCESS_KEY=local-admin-secret-DEV-ONLY \
  aws --endpoint-url http://127.0.0.1:8333 s3 ls
```

## Cấu trúc

```
data-platform/
├── Makefile                  # make up / test / shell / clean
├── pyproject.toml            # uv: công cụ và test Python
├── docs/
│   ├── adr/                  # quyết định kiến trúc
│   └── architecture/         # tài liệu từng tầng
├── local/                    # môi trường phát triển ở máy local
│   ├── docker-compose.yml
│   ├── .env.example
│   ├── config/seaweedfs/     # identity S3
│   └── scripts/              # khởi tạo bucket
└── tests/
    └── objectstore/          # test tương thích S3 và test bảo mật
```

Sẽ thêm dần: `deploy/` (Helm, Kubernetes), `services/objectstore/` (gateway
S3-native), catalog, `pipelines/`, `transform/dbt/`.

## Tài liệu

- [Object storage](docs/architecture/object-storage.md)
- [ADR 0001: SeaweedFS ở chế độ chỉ phục vụ S3](docs/adr/0001-object-storage-seaweedfs-s3-only.md)
