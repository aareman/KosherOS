"""Render versioned downloads from the published Stable and Edge manifests."""
import json
import re
from urllib.request import Request, urlopen

PUBLIC = "https://downloads.pom-os.com"


def installer(info, *, edge=False):
    if not isinstance(info, dict):
        return None
    version, sha, url, size = (info.get(k) for k in ("version", "sha256", "url", "bytes"))
    if not all(isinstance(v, str) for v in (version, sha, url)):
        return None
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", version) or not re.fullmatch(r"[0-9a-f]{64}", sha):
        return None
    if type(size) is not int or size <= 0:
        return None
    folder = "edge" if edge else "releases"
    prefix = f"{PUBLIC}/{folder}/{version}/{sha}/"
    if not url.startswith(prefix) or not re.fullmatch(r"[A-Za-z0-9._-]+-x86_64\.iso", url[len(prefix):]):
        return None
    if edge and url != f"{prefix}POM-OS-Edge-{version[1:]}-x86_64.iso":
        return None
    if not edge and url[len(prefix):].startswith("POM-OS-Edge-"):
        return None
    tag = f"edge-{version}" if edge else version
    assets = f"https://github.com/aareman/pom-os/releases/download/{tag}"
    return dict(version=version, url=url, sha=sha, size=f"{size:,}", gb=f"{size / 1e9:.2f}",
                channel="Edge" if edge else "Stable", assets=assets)


def published(*, edge=False):
    pointer = "edge" if edge else "latest"
    request = Request(f"{PUBLIC}/{pointer}.json", headers={"User-Agent": "POM-OS-Docs/1.0 (+https://pom-os.com/)"})
    try:
        with urlopen(request, timeout=5) as response:
            if response.geturl() == request.full_url:
                return installer(json.loads(response.read(8192)), edge=edge)
    except (OSError, ValueError):
        pass
    return None


def on_config(config):
    config.extra["installer"] = published()
    config.extra["edge_installer"] = published(edge=True)
    return config


def download(item):
    label = f"{item['channel']} {item['version']}"
    return f"""[Download {label} ISO]({item['url']}){{ .md-button .md-button--primary }}

x86_64 · {item['gb']} GB ({item['size']} bytes)

**SHA-256** `{item['sha']}`

[Checksum file]({item['assets']}/SHA256SUMS) · [Signature bundle]({item['assets']}/SHA256SUMS.bundle)"""


def on_page_markdown(markdown, page, config, **kwargs):
    if page.file.src_uri != "install.md":
        return markdown
    stable = config.extra["installer"]
    edge = config.extra.get("edge_installer")
    blocks = []
    if stable:
        blocks.append(download(stable))
    if edge:
        blocks.append("**Edge is for testing.** This installer receives early updates. "
                      "Use a spare computer and back up your files first.\n\n" + download(edge))
    if not blocks:
        blocks.append("No stable ISO or Edge ISO was available when this guide was built. "
                      "Check the [release history](releases.md) for available downloads.")
    return markdown.replace("<!-- installer-downloads -->", "\n\n".join(blocks))
