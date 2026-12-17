"""Publish immutable installer bytes. Only the last step may move latest.json."""
import hashlib
import json
import os
import re
import secrets
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen

USER_AGENT = "POM-OS-Release-Check/1.0 (+https://pom-os.com/)"
PART = 64 * 1024**2
RANGE_ATTEMPTS = 6
RANGE_WAIT = 5  # seconds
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
    request = Request(f"{PUBLIC}/{key}", headers={"User-Agent": USER_AGENT})
    with urlopen(request, timeout=120) as response:
        if response.status != 200 or response.geturl() != f"{PUBLIC}/{key}" or digest(response) != sha:
            raise ValueError("Public checksum mismatch or unexpected redirect")
    request.add_header("Range", "bytes=0-15")
    source.seek(0)
    start = source.read(16)
    # A Cloudflare location answers its first range request for a file too
    # large to cache with the whole file, and honors ranges after that.
    for attempt in range(RANGE_ATTEMPTS):
        if attempt:
            time.sleep(RANGE_WAIT)
        with urlopen(request, timeout=60) as response:
            if response.status == 206:
                if response.read(17) != start:
                    raise ValueError("Public download resumes with the wrong bytes")
                return
        print(f"Range request {attempt + 1} of {RANGE_ATTEMPTS} got the whole file.")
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


def manifest(path, version, image, channel="stable"):
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("Expected a version like v1.2.3")
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", image):
        raise ValueError("Invalid image digest")
    if not re.fullmatch(r"[A-Za-z0-9._-]+-x86_64\.iso", path.name):
        raise ValueError("Invalid installer filename")
    with path.open("rb") as stream:
        sha = digest(stream)
    if channel not in ("stable", "edge"):
        raise ValueError("Unknown installer channel")
    if (channel == "edge") != path.name.startswith("POM-OS-Edge-"):
        raise ValueError("Installer name does not match channel")
    prefix = "edge" if channel == "edge" else "releases"
    key = f"{prefix}/{version}/{sha}/{path.name}"
    return dict(version=version, image=image, bytes=path.stat().st_size,
                sha256=sha, url=f"{PUBLIC}/{key}")


def publish_latest(client, bucket, info, repo, channel="stable"):
    # Both destinations use the verified manifest. Do not cache the moving pointer.
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise ValueError("Invalid repository")
    edge = channel == "edge"
    prefix = "edge" if edge else "releases"
    if channel not in ("stable", "edge") or not info["url"].startswith(f"{PUBLIC}/{prefix}/"):
        raise ValueError("Wrong channel for download page")
    pointer = "edge" if edge else "latest"
    label = "Edge testing" if edge else "Stable"
    warning = "<p>For testing on a spare computer. This installation follows Edge updates.</p>" if edge else ""
    tag = ("edge-" if edge else "") + info["version"]
    release = f"https://github.com/{repo}/releases/tag/{tag}"
    assets = f"https://github.com/{repo}/releases/download/{tag}"
    page = f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{label} installer {info['version']}</title>
<style>body{{max-width:36rem;margin:12vh auto;padding:1rem;background:#fff8f4;
color:#321323;font:1.2rem/1.6 system-ui}}a{{color:#a00d41}}</style>
<h1>{label} installer {info['version']}</h1>
{warning}
<p><a href="{info['url']}">Download the x86_64 ISO</a> ({info['bytes']:,} bytes)</p>
<p>SHA-256<br><code style="overflow-wrap:anywhere">{info['sha256']}</code></p>
<p><a href="{assets}/SHA256SUMS">Checksum file</a> ·
<a href="{assets}/SHA256SUMS.bundle">Signature bundle</a> ·
<a href="{release}">Release notes</a></p>
<p>Verify the download and back up your files before installing.
Installation erases the selected disk.</p></html>"""
    for key, data, mime in [(f"{pointer}.json", json.dumps(info, indent=2) + "\n", "application/json"),
                            (f"{pointer}.html", page, "text/html; charset=utf-8")]:
        client.put_object(Bucket=bucket, Key=key, Body=data.encode(), ContentType=mime,
                          CacheControl="no-store")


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
    channel = os.environ.get("INSTALLER_CHANNEL", "stable")
    info = manifest(path, os.environ["VERSION_TAG"], os.environ["IMAGE_DIGEST"], channel)
    if info["sha256"] != os.environ["ISO_SHA256"]:
        raise ValueError("Installer changed in transit")
    if action == "upload":
        with path.open("rb") as stream:
            upload(client, bucket, info["url"].removeprefix(PUBLIC + "/"), stream, info["sha256"])
        Path("installer.json").write_text(json.dumps(info, indent=2) + "\n")
        Path("SHA256SUMS").write_text(f"{info['sha256']}  {path.name}\n"
                                      f"# {info['version']} {info['image']}\n")
        print(info["url"], info["bytes"], "bytes")
    elif (action, channel) in (("latest", "stable"), ("edge", "edge")):
        if json.loads(Path("installer.json").read_text()) != info:
            raise ValueError("Manifest changed")
        publish_latest(client, bucket, info, os.environ["GITHUB_REPOSITORY"], channel)
    else:
        raise ValueError("Unknown action")


if __name__ == "__main__":
    main(sys.argv[1])
