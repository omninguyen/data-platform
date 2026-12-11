"""Clients must not be able to bypass the S3 gateway.

These checks reach internal services through `docker compose exec`, so they
run only against the local stack (make up). They are skipped elsewhere.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

COMPOSE_FILE = Path(__file__).resolve().parents[2] / "local" / "docker-compose.yml"

pytestmark = pytest.mark.security


def in_stack(service: str, script: str) -> str:
    if shutil.which("docker") is None:
        pytest.skip("docker is not available")
    result = subprocess.run(
        ["docker", "compose", "-f", str(COMPOSE_FILE), "exec", "-T", service, "sh", "-c", script],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode != 0 and "is not running" in result.stderr:
        pytest.skip(f"local stack is not running: {result.stderr.strip()}")
    return result.stdout + result.stderr


def http_status(service: str, wget_args: str) -> str:
    out = in_stack(service, f"wget -S -O /dev/null {wget_args} 2>&1 || true")
    for line in out.splitlines():
        if "HTTP/" in line:
            return line.strip()
    return out.strip()


@pytest.fixture(scope="module")
def fid() -> str:
    out = in_stack("s3", "wget -q -O- http://master:9333/dir/assign")
    assert '"fid"' in out, out
    return out.split('"fid":"', 1)[1].split('"', 1)[0]


def test_volume_rejects_write_without_jwt(fid):
    assert "401" in http_status("s3", f"--post-data=bypass http://volume:8080/{fid}")


def test_volume_rejects_read_without_jwt(fid):
    assert "401" in http_status("s3", f"http://volume:8080/{fid}")


@pytest.fixture
def probe_object():
    from conftest import ADMIN, make_client

    s3 = make_client(*ADMIN)
    s3.put_object(Bucket="lake-warehouse", Key="_it/filer-probe.txt", Body=b"secret")
    yield "/buckets/lake-warehouse/_it/filer-probe.txt"
    s3.delete_object(Bucket="lake-warehouse", Key="_it/filer-probe.txt")


def test_filer_http_does_not_serve_objects(probe_object):
    # -disableHttp keeps the port open but answers 404 to every file request.
    assert "404" in http_status("s3", f"http://filer:8888{probe_object}")


def test_filer_http_does_not_accept_writes():
    assert "404" in http_status("s3", "--post-data=x http://filer:8888/buckets/lake-warehouse/_it/hack.txt")
