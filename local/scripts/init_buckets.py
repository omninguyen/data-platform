"""Create the lakehouse buckets and their lifecycle rules (idempotent).

Uses only the S3 API, so it works against any S3-compatible backend:
SeaweedFS today, the platform's own gateway later.

    uv run python local/scripts/init_buckets.py
"""

from __future__ import annotations

import os

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

ENDPOINT = os.environ.get("S3_ENDPOINT", "http://127.0.0.1:8333")
ACCESS_KEY = os.environ.get("S3_ADMIN_ACCESS_KEY", "local-admin")
SECRET_KEY = os.environ.get("S3_ADMIN_SECRET_KEY", "local-admin-secret-DEV-ONLY")

# bucket -> days after which objects expire (None = no lifecycle rule).
# lake-warehouse has no rule on purpose: Iceberg manages its own files
# (expire_snapshots / remove_orphan_files); a storage-side expiry would
# delete files that live table snapshots still reference.
BUCKETS: dict[str, int | None] = {
    "lake-landing": 90,
    "lake-warehouse": None,
    "lake-scratch": 7,
    "platform-logs": 30,
}


def client():
    return boto3.client(
        "s3",
        endpoint_url=ENDPOINT,
        aws_access_key_id=ACCESS_KEY,
        aws_secret_access_key=SECRET_KEY,
        region_name="us-east-1",
        config=Config(s3={"addressing_style": "path"}),
    )


def ensure_bucket(s3, name: str) -> None:
    try:
        s3.create_bucket(Bucket=name)
        print(f"created bucket {name}")
    except ClientError as e:
        if e.response["Error"]["Code"] in ("BucketAlreadyOwnedByYou", "BucketAlreadyExists"):
            print(f"bucket {name} already exists")
        else:
            raise


def ensure_expiry(s3, name: str, days: int) -> None:
    s3.put_bucket_lifecycle_configuration(
        Bucket=name,
        LifecycleConfiguration={
            "Rules": [
                {
                    "ID": f"expire-after-{days}d",
                    "Status": "Enabled",
                    "Filter": {"Prefix": ""},
                    "Expiration": {"Days": days},
                    "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 1},
                }
            ]
        },
    )
    print(f"  lifecycle on {name}: expire after {days} days")


def main() -> None:
    s3 = client()
    for name, days in BUCKETS.items():
        ensure_bucket(s3, name)
        if days is not None:
            ensure_expiry(s3, name, days)


if __name__ == "__main__":
    main()
