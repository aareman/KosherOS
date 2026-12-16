"""Render versioned downloads only when R2 has published a stable manifest."""
import json
import re
from urllib.request import Request, urlopen

PUBLIC = "https://downloads.pom-os.com"


def installer(info):
    if not isinstance(info, dict):
        return None
    version, sha, url, size = (info.get(k) for k in ("version", "sha256", "url", "bytes"))
    if not all(isinstance(v, str) for v in (version, sha, url)):
        return None
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", version) or not re.fullmatch(r"[0-9a-f]{64}", sha):
        return None
    if type(size) is not int or size <= 0:
        return None
    prefix = f"{PUBLIC}/releases/{version}/{sha}/"
    if not url.startswith(prefix) or not re.fullmatch(r"[A-Za-z0-9._-]+-x86_64\.iso", url[len(prefix):]):
        return None
    assets = f"https://github.com/aareman/KosherOS/releases/download/{version}"
    return dict(version=version, url=url, sha=sha, size=f"{size:,}", assets=assets)


def on_config(config):
    config.extra["installer"] = None
    request = Request(f"{PUBLIC}/latest.json", headers={"User-Agent": "POM-OS-Docs/1.0 (+https://pom-os.com/)"})
    try:
        with urlopen(request, timeout=5) as response:
            if response.geturl() == request.full_url:
                config.extra["installer"] = installer(json.loads(response.read(8192)))
    except (OSError, ValueError):
        # Offline builds and the period before the first promotion have no manifest.
        pass
    return config


def on_page_markdown(markdown, page, config, **kwargs):
    if page.file.src_uri != "install.md":
        return markdown
    item = config.extra["installer"]
    if item:
        block = f"""[Download the {item['version']} x86_64 ISO]({item['url']}) ({item['size']} bytes)

**SHA-256** `{item['sha']}`

[Checksum file]({item['assets']}/SHA256SUMS) · [Signature bundle]({item['assets']}/SHA256SUMS.bundle)"""
    else:
        block = "No stable ISO was available to verify when this guide was built. Check the release notes before proceeding."
    return markdown.replace("<!-- stable-download -->", block)
