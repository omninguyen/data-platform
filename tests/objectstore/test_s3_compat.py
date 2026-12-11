"""S3 behaviour the lakehouse depends on.

These tests talk only to the S3 API, so the same suite judges SeaweedFS
today and the platform's own S3-native gateway later.
"""

from __future__ import annotations

import hashlib
import os

import pytest
from botocore.exceptions import ClientError


# Which S3 server is under test. Known gaps of a backend are marked xfail
# (strict), so the suite reports a fix as soon as one lands.
BACKEND = os.environ.get("S3_BACKEND", "seaweedfs")


def error_code(exc: ClientError) -> str:
    return exc.response["Error"]["Code"]


def list_keys(s3, bucket: str, **kwargs) -> list[str]:
    keys: list[str] = []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, **kwargs):
        keys += [o["Key"] for o in page.get("Contents", [])]
    return keys


# --- basic object operations -------------------------------------------------


def test_put_get_roundtrip_and_etag(s3, bucket):
    body = os.urandom(256 * 1024)
    put = s3.put_object(Bucket=bucket, Key="t/data.bin", Body=body)
    assert put["ETag"].strip('"') == hashlib.md5(body).hexdigest()

    got = s3.get_object(Bucket=bucket, Key="t/data.bin")
    assert got["Body"].read() == body
    assert got["ContentLength"] == len(body)


def test_read_after_overwrite_is_consistent(s3, bucket):
    for i in range(5):
        s3.put_object(Bucket=bucket, Key="metadata/v.json", Body=f"version-{i}".encode())
        assert s3.get_object(Bucket=bucket, Key="metadata/v.json")["Body"].read() == f"version-{i}".encode()


def test_range_reads_like_a_parquet_reader(s3, bucket):
    body = bytes(range(256)) * 4096  # 1 MiB
    s3.put_object(Bucket=bucket, Key="part-0.parquet", Body=body)

    # footer: the last 8 bytes (suffix range)
    tail = s3.get_object(Bucket=bucket, Key="part-0.parquet", Range="bytes=-8")
    assert tail["Body"].read() == body[-8:]
    assert tail["ResponseMetadata"]["HTTPStatusCode"] == 206

    # a column chunk in the middle
    mid = s3.get_object(Bucket=bucket, Key="part-0.parquet", Range="bytes=100000-100999")
    assert mid["Body"].read() == body[100000:101000]


def test_delete_then_not_found(s3, bucket):
    s3.put_object(Bucket=bucket, Key="gone.txt", Body=b"x")
    s3.delete_object(Bucket=bucket, Key="gone.txt")
    with pytest.raises(ClientError) as exc:
        s3.head_object(Bucket=bucket, Key="gone.txt")
    assert exc.value.response["ResponseMetadata"]["HTTPStatusCode"] == 404


def test_multipart_upload_etag(s3, bucket):
    part_size = 5 * 1024 * 1024
    parts_data = [os.urandom(part_size), os.urandom(1024)]
    upload = s3.create_multipart_upload(Bucket=bucket, Key="big/file.parquet")
    parts = []
    for n, data in enumerate(parts_data, start=1):
        r = s3.upload_part(Bucket=bucket, Key="big/file.parquet", UploadId=upload["UploadId"], PartNumber=n, Body=data)
        parts.append({"PartNumber": n, "ETag": r["ETag"]})
    done = s3.complete_multipart_upload(
        Bucket=bucket, Key="big/file.parquet", UploadId=upload["UploadId"], MultipartUpload={"Parts": parts}
    )

    digest = hashlib.md5(b"".join(hashlib.md5(d).digest() for d in parts_data)).hexdigest()
    assert done["ETag"].strip('"') == f"{digest}-2"
    assert s3.get_object(Bucket=bucket, Key="big/file.parquet")["Body"].read() == b"".join(parts_data)


def test_conditional_put_if_none_match(s3, bucket):
    s3.put_object(Bucket=bucket, Key="commit/00001.json", Body=b"a", IfNoneMatch="*")
    with pytest.raises(ClientError) as exc:
        s3.put_object(Bucket=bucket, Key="commit/00001.json", Body=b"b", IfNoneMatch="*")
    assert exc.value.response["ResponseMetadata"]["HTTPStatusCode"] == 412
    assert s3.get_object(Bucket=bucket, Key="commit/00001.json")["Body"].read() == b"a"


# --- keys and listing --------------------------------------------------------

SPECIAL_KEYS = [
    "space in name.parquet",
    "plus+sign.parquet",
    "dữ-liệu/tệp.parquet",
    "percent%2Fencoded",
    pytest.param(
        "a//double-slash",
        marks=pytest.mark.xfail(
            BACKEND == "seaweedfs",
            strict=True,
            reason="filer stores keys as a directory tree: 'a//b' is listed as 'a/b'",
        ),
    ),
    "dir-marker/",
]


@pytest.mark.parametrize("key", SPECIAL_KEYS)
def test_special_keys_roundtrip(s3, bucket, key):
    s3.put_object(Bucket=bucket, Key=key, Body=key.encode())
    assert s3.get_object(Bucket=bucket, Key=key)["Body"].read() == key.encode()
    assert key in list_keys(s3, bucket)


def test_list_with_delimiter(s3, bucket):
    for key in ["db/t1/data/a.parquet", "db/t1/data/b.parquet", "db/t1/metadata/v1.json", "db/t2/x", "db/readme"]:
        s3.put_object(Bucket=bucket, Key=key, Body=b"x")

    r = s3.list_objects_v2(Bucket=bucket, Prefix="db/", Delimiter="/")
    assert [p["Prefix"] for p in r["CommonPrefixes"]] == ["db/t1/", "db/t2/"]
    assert [o["Key"] for o in r["Contents"]] == ["db/readme"]


def test_list_prefix_not_ending_in_slash(s3, bucket):
    for key in ["logs/2026-12-10.log", "logs/2026-12-11.log", "logs/2026-11-30.log"]:
        s3.put_object(Bucket=bucket, Key=key, Body=b"x")
    assert list_keys(s3, bucket, Prefix="logs/2026-12") == ["logs/2026-12-10.log", "logs/2026-12-11.log"]


def test_list_pagination(s3, bucket):
    keys = [f"p/{i:04d}" for i in range(25)]
    for key in keys:
        s3.put_object(Bucket=bucket, Key=key, Body=b"x")
    assert list_keys(s3, bucket, Prefix="p/", PaginationConfig={"PageSize": 7}) == keys


def test_list_is_byte_ordered(s3, bucket):
    # S3 returns keys in UTF-8 byte order. '-' (0x2d) and '.' (0x2e) sort
    # before '/' (0x2f), and '0' (0x30) after it, so "a/b" belongs between
    # "a.b" and "a0". A store that lists directory by directory gets this wrong.
    keys = ["a-b", "a.b", "a/b", "a0", "B", "é"]
    for key in keys:
        s3.put_object(Bucket=bucket, Key=key, Body=b"x")
    assert list_keys(s3, bucket) == sorted(keys, key=lambda k: k.encode())


# --- authentication and authorisation -----------------------------------------


def test_wrong_secret_is_rejected(bucket):
    from conftest import ADMIN, make_client

    bad = make_client(ADMIN[0], "not-the-secret")
    with pytest.raises(ClientError) as exc:
        bad.list_objects_v2(Bucket=bucket)
    assert error_code(exc.value) == "SignatureDoesNotMatch"


def test_engine_identity_is_scoped(engine_s3):
    engine_s3.put_object(Bucket="lake-warehouse", Key="_it/probe", Body=b"x")
    assert engine_s3.get_object(Bucket="lake-warehouse", Key="_it/probe")["Body"].read() == b"x"
    engine_s3.delete_object(Bucket="lake-warehouse", Key="_it/probe")

    # read-only on the landing zone
    with pytest.raises(ClientError) as exc:
        engine_s3.put_object(Bucket="lake-landing", Key="_it/probe", Body=b"x")
    assert error_code(exc.value) == "AccessDenied"

    # no admin rights
    with pytest.raises(ClientError) as exc:
        engine_s3.create_bucket(Bucket="it-engine-must-not-create")
    assert error_code(exc.value) == "AccessDenied"
