"""Publish immutable installer bytes. Only the last step may move latest.json."""
import hashlib
import json
import os
import re
import secrets
import sys
from pathlib import Path
from urllib.request import Request, urlopen

PART = 64 * 1024**2
PUBLIC = "https://downloads.pom-os.com"


def digest(stream):
    return hashlib.file_digest(stream, "sha256").hexdigest()


def upload(client, bucket, key, source, sha, part_size=PART):
    args = dict(Bucket=bucket, Key=key)
    response = client.list_objects_v2(Bucket=bucket, Prefix=key, MaxKeys=1)
    if any(obj["Key"] == key for obj in response.get("Contents", [])):
        print("Object already exists. Checking its bytes before reuse.")
    else:
        upload_id = client.create_multipart_upload(
            **args, ContentType="application/octet-stream",
            CacheControl="public, max-age=31536000, immutable")["UploadId"]
        parts = []
        try:
            while data := source.read(part_size):
                number = len(parts) + 1
                part = client.upload_part(**args, UploadId=upload_id, PartNumber=number, Body=data)
                parts.append({"PartNumber": number, "ETag": part["ETag"]})
            client.complete_multipart_upload(**args, UploadId=upload_id,
                                             MultipartUpload={"Parts": parts}, IfNoneMatch="*")
        except BaseException:
            client.abort_multipart_upload(**args, UploadId=upload_id)
            raise
    result = client.get_object(**args)
    with result["Body"] as stream:
        if digest(stream) != sha:
            raise ValueError("R2 checksum mismatch")
    with urlopen(f"{PUBLIC}/{key}", timeout=120) as response:
        if response.status != 200 or response.geturl() != f"{PUBLIC}/{key}" or digest(response) != sha:
            raise ValueError("Public checksum mismatch or unexpected redirect")
    request = Request(f"{PUBLIC}/{key}", headers={"Range": "bytes=0-15"})
    source.seek(0)
    with urlopen(request, timeout=60) as response:
        if response.status != 206 or response.read(17) != source.read(16):
            raise ValueError("Public download cannot resume")


def probe(client, bucket):
    import io
    key = "checks/" + secrets.token_hex(20) + ".bin"
    data = secrets.token_bytes(6 * 1024**2)
    try:
        upload(client, bucket, key, io.BytesIO(data), hashlib.sha256(data).hexdigest(), part_size=5 * 1024**2)
        print("R2 and public download checks passed, including range requests.")
    finally:
        client.delete_object(Bucket=bucket, Key=key)


def manifest(path, version, image):
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("Expected a version like v1.2.3")
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", image):
        raise ValueError("Invalid image digest")
    if not re.fullmatch(r"[A-Za-z0-9._-]+-x86_64\.iso", path.name):
        raise ValueError("Invalid installer filename")
    with path.open("rb") as stream:
        sha = digest(stream)
    key = f"releases/{version}/{sha}/{path.name}"
    return dict(version=version, image=image, bytes=path.stat().st_size,
                sha256=sha, url=f"{PUBLIC}/{key}")


def main(action):
    import boto3
    from botocore.config import Config

    endpoint = os.environ["R2_ENDPOINT"].rstrip("/")
    if not re.fullmatch(r"https://[a-f0-9]{32}(\.(eu|fedramp))?\.r2\.cloudflarestorage\.com", endpoint):
        raise ValueError("Expected an R2 S3 endpoint")
    if os.environ["R2_PUBLIC_URL"].rstrip("/") != PUBLIC:
        raise ValueError("Unexpected public domain")
    bucket = os.environ["R2_BUCKET"]
    client = boto3.client("s3", endpoint_url=endpoint, region_name="auto",
                          config=Config(request_checksum_calculation="when_required",
                                        retries={"mode": "standard", "total_max_attempts": 5}))
    if action == "probe":
        probe(client, bucket)
        return
    path, = Path("media").glob("*.iso")
    info = manifest(path, os.environ["VERSION_TAG"], os.environ["IMAGE_DIGEST"])
    if info["sha256"] != os.environ["ISO_SHA256"]:
        raise ValueError("Installer changed in transit")
    if action == "upload":
        with path.open("rb") as stream:
            upload(client, bucket, info["url"].removeprefix(PUBLIC + "/"), stream, info["sha256"])
        Path("installer.json").write_text(json.dumps(info, indent=2) + "\n")
        Path("SHA256SUMS").write_text(f"{info['sha256']}  {path.name}\n")
        print(info["url"], info["bytes"], "bytes")
    elif action == "latest":
        if json.loads(Path("installer.json").read_text()) != info:
            raise ValueError("Manifest changed")
        client.put_object(Bucket=bucket, Key="latest.json", Body=Path("installer.json").read_bytes(),
                          ContentType="application/json", CacheControl="no-store")
    else:
        raise ValueError("Unknown action")


if __name__ == "__main__":
    main(sys.argv[1])
