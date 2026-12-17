"""Installer publication checks without network or release credentials."""
import hashlib
import importlib.util
import io
from pathlib import Path
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).parents[2]
spec = importlib.util.spec_from_file_location("installer_r2", ROOT / "scripts/installer_r2.py")
r2 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r2)
DATA = b"0123456789abcdef" * 5
SHA = hashlib.sha256(DATA).hexdigest()
KEY = "releases/v1.2.3/example.iso"


class Response(io.BytesIO):
    def __init__(self, data, status):
        super().__init__(data)
        self.status = status

    def geturl(self):
        return f"{r2.PUBLIC}/{KEY}"


@pytest.fixture
def client(monkeypatch):
    s3 = Mock()
    s3.list_objects_v2.return_value = {}
    s3.create_multipart_upload.return_value = {"UploadId": "test"}
    s3.upload_part.return_value = {"ETag": "tag"}
    s3.get_object.return_value = {"Body": io.BytesIO(DATA)}
    monkeypatch.setattr(r2, "urlopen", Mock(side_effect=[
        Response(DATA, 200), Response(DATA[:16], 206)]))
    monkeypatch.setattr(r2.time, "sleep", Mock())
    return s3


def publish(client):
    r2.upload(client, "bucket", KEY, io.BytesIO(DATA), SHA, part_size=32)


def test_new_upload_is_conditional_and_resumable(client):
    publish(client)
    assert [call.kwargs["PartNumber"] for call in client.upload_part.call_args_list] == [1, 2, 3]
    assert client.complete_multipart_upload.call_args.kwargs["IfNoneMatch"] == "*"
    for call in r2.urlopen.call_args_list:
        assert call.args[0].get_header("User-agent") == r2.USER_AGENT
    assert r2.urlopen.call_args.args[0].headers["Range"] == "bytes=0-15"


def test_existing_bytes_are_verified_without_overwriting(client):
    client.list_objects_v2.return_value = {"Contents": [{"Key": KEY}]}
    publish(client)
    client.create_multipart_upload.assert_not_called()
    client.get_object.assert_called_once()


def test_partial_upload_aborts(client):
    client.upload_part.side_effect = OSError("offline")
    with pytest.raises(OSError):
        publish(client)
    client.abort_multipart_upload.assert_called_once()
    client.complete_multipart_upload.assert_not_called()
    r2.urlopen.assert_not_called()


def test_corrupt_storage_never_reaches_public_check(client):
    client.get_object.return_value = {"Body": io.BytesIO(b"bad")}
    with pytest.raises(ValueError, match="R2 checksum"):
        publish(client)
    r2.urlopen.assert_not_called()


def test_public_corruption_stops_publication(client):
    r2.urlopen.side_effect = [Response(b"bad", 200)]
    with pytest.raises(ValueError, match="Public checksum"):
        publish(client)


def test_a_location_that_ignores_the_first_range_is_asked_again(client):
    r2.urlopen.side_effect = [Response(DATA, 200), Response(DATA, 200), Response(DATA[:16], 206)]
    publish(client)
    assert r2.time.sleep.call_count == 1


def test_ranges_that_never_work_stop_publication(client):
    r2.urlopen.side_effect = [Response(DATA, 200) for _ in range(1 + r2.RANGE_ATTEMPTS)]
    with pytest.raises(ValueError, match="cannot resume"):
        publish(client)
    assert r2.urlopen.call_count == 1 + r2.RANGE_ATTEMPTS


def test_wrong_bytes_in_a_range_stop_publication_at_once(client):
    r2.urlopen.side_effect = [Response(DATA, 200), Response(b"x" * 16, 206)]
    with pytest.raises(ValueError, match="wrong bytes"):
        publish(client)


def test_probe_cleans_up_even_on_failure(client, monkeypatch):
    monkeypatch.setattr(r2, "upload", Mock(side_effect=OSError("offline")))
    with pytest.raises(OSError):
        r2.probe(client, "bucket")
    assert client.delete_object.call_args.kwargs["Key"].startswith("checks/")


def test_manifest_names_exact_bytes_and_image(tmp_path):
    path = tmp_path / "OS-1.2.3-x86_64.iso"
    path.write_bytes(DATA)
    image = "sha256:" + "a" * 64
    info = r2.manifest(path, "v1.2.3", image)
    assert info == dict(version="v1.2.3", image=image, bytes=len(DATA), sha256=SHA,
                        url=f"{r2.PUBLIC}/releases/v1.2.3/{SHA}/{path.name}")
    with pytest.raises(ValueError):
        r2.manifest(path, "../test", image)
    with pytest.raises(ValueError):
        r2.manifest(path, "v1.2.3", "stable")


def test_probe_only_and_release_permissions():
    yaml = pytest.importorskip("yaml")
    workflow = (ROOT / ".github/workflows/release-stable.yml").read_text()
    jobs = yaml.safe_load(workflow)["jobs"]
    assert jobs["probe"]["if"] == "github.ref == 'refs/heads/master'"
    assert jobs["probe"]["environment"] == "releases"
    assert jobs["build"]["needs"] == "probe"
    assert jobs["build"]["if"] == "inputs.channel == 'edge' || inputs.version != ''"
    assert "environment" not in jobs["build"]
    assert "secrets." not in str(jobs["build"])
    assert jobs["promote"]["needs"] == "build"
    assert jobs["promote"]["environment"] == "releases"
    assert workflow.index("installer_r2.py upload") < workflow.index("installer-assets.sh")
    assert workflow.index("installer-assets.sh") < workflow.index("gh release edit")
    assert workflow.index("gh release edit") < workflow.index("installer_r2.py latest")


def test_only_the_tested_hash_can_advance_stable():
    yaml = pytest.importorskip("yaml")
    workflow = yaml.safe_load((ROOT / ".github/workflows/release-stable.yml").read_text())
    steps = workflow["jobs"]["promote"]["steps"]
    changes = [step for step in steps if "gh release edit" in step.get("run", "")
               or "installer_r2.py latest" in step.get("run", "")]
    assert len(changes) == 2
    for step in changes:
        assert step["if"] == "inputs.channel == 'stable' && inputs.tested_sha256 != '' && inputs.tested_sha256 == needs.build.outputs.sha"


def test_latest_page_and_manifest_link_the_same_bytes(client, tmp_path):
    path = tmp_path / "OS-1.2.3-x86_64.iso"
    path.write_bytes(DATA)
    info = r2.manifest(path, "v1.2.3", "sha256:" + "a" * 64)
    r2.publish_latest(client, "bucket", info, "owner/repo")
    objects = {call.kwargs["Key"]: call.kwargs for call in client.put_object.call_args_list}
    assert set(objects) == {"latest.json", "latest.html"}
    for item in objects.values():
        assert info["url"].encode() in item["Body"]
        assert item["CacheControl"] == "no-store"
    assert SHA.encode() in objects["latest.html"]["Body"]
    assert b"/releases/download/v1.2.3/SHA256SUMS.bundle" in objects["latest.html"]["Body"]
    assert b"github.com/owner/repo/releases/tag/v1.2.3" in objects["latest.html"]["Body"]


def test_edge_iso_cannot_replace_stable_download(client, tmp_path):
    path = tmp_path / "POM-OS-Edge-0.33.0-x86_64.iso"
    path.write_bytes(DATA)
    image = "sha256:" + "a" * 64
    info = r2.manifest(path, "v0.33.0", image, "edge")
    assert info["url"] == f"{r2.PUBLIC}/edge/v0.33.0/{SHA}/{path.name}"
    with pytest.raises(ValueError):
        r2.manifest(path, "v0.33.0", image)
    with pytest.raises(ValueError):
        r2.publish_latest(client, "bucket", info, "owner/repo")
    client.put_object.assert_not_called()
    r2.publish_latest(client, "bucket", info, "owner/repo", "edge")
    objects = {call.kwargs["Key"]: call.kwargs["Body"] for call in client.put_object.call_args_list}
    assert set(objects) == {"edge.json", "edge.html"}
    assert b"/releases/download/edge-v0.33.0/SHA256SUMS.bundle" in objects["edge.html"]
    assert b"follows Edge" in objects["edge.html"]


def test_edge_is_opt_in_and_cannot_promote_a_tested_checksum():
    yaml = pytest.importorskip("yaml")
    workflow = yaml.safe_load((ROOT / ".github/workflows/release-stable.yml").read_text())
    inputs = workflow.get("on", workflow.get(True))["workflow_dispatch"]["inputs"]
    assert inputs["channel"]["default"] == "stable"
    assert set(inputs["channel"]["options"]) == {"stable", "edge"}
    build = next(s["run"] for s in workflow["jobs"]["build"]["steps"] if s.get("id") == "build")
    assert '"$IMAGE:$INSTALLER_CHANNEL"' in build
    assert 'docker://$IMAGE:edge' in build
    assert 'if [[ -n "$TESTED_SHA256" ]]' in build.split("edge)")[1].split(";;")[0]
    edge = next(s for s in workflow["jobs"]["promote"]["steps"] if s.get("run", "").endswith("installer_r2.py edge"))
    assert edge["if"] == "inputs.channel == 'edge'"


def test_blank_edge_version_reads_the_image_label_and_checks_its_tag():
    yaml = pytest.importorskip("yaml")
    jobs = yaml.safe_load((ROOT / ".github/workflows/release-stable.yml").read_text())["jobs"]
    build = next(s["run"] for s in jobs["build"]["steps"] if s.get("id") == "build")
    assert 'if [[ -z "$VERSION_TAG" ]]' in build
    assert 'org.opencontainers.image.version' in build
    assert 'VERSION_TAG="v$label"' in build
    assert 'if [[ "$digest" != "$edge_digest" ]]' in build
    assert 'echo "version=$VERSION_TAG"' in build
    assert jobs["promote"]["env"]["VERSION_TAG"] == "${{ needs.build.outputs.version }}"
