from __future__ import annotations

import os
import uuid

import boto3
import pytest
from botocore.config import Config

ENDPOINT = os.environ.get("S3_ENDPOINT", "http://127.0.0.1:8333")

ADMIN = (
    os.environ.get("S3_ADMIN_ACCESS_KEY", "local-admin"),
    os.environ.get("S3_ADMIN_SECRET_KEY", "local-admin-secret-DEV-ONLY"),
)
ENGINE = (
    os.environ.get("S3_ENGINE_ACCESS_KEY", "local-engine"),
    os.environ.get("S3_ENGINE_SECRET_KEY", "local-engine-secret-DEV-ONLY"),
)


def make_client(access_key: str, secret_key: str):
    return boto3.client(
        "s3",
        endpoint_url=ENDPOINT,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        region_name="us-east-1",
        config=Config(s3={"addressing_style": "path"}, retries={"max_attempts": 1}),
    )


@pytest.fixture(scope="session")
def s3():
    return make_client(*ADMIN)


@pytest.fixture(scope="session")
def engine_s3():
    return make_client(*ENGINE)


@pytest.fixture
def bucket(s3):
    """A fresh bucket per test, emptied and removed afterwards."""
    name = f"it-{uuid.uuid4().hex[:12]}"
    s3.create_bucket(Bucket=name)
    yield name
    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=name):
        for obj in page.get("Contents", []):
            s3.delete_object(Bucket=name, Key=obj["Key"])
    for upload in s3.list_multipart_uploads(Bucket=name).get("Uploads", []):
        s3.abort_multipart_upload(Bucket=name, Key=upload["Key"], UploadId=upload["UploadId"])
    s3.delete_bucket(Bucket=name)
