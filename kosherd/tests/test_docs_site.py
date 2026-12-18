"""The docs site's generated pages, and that what it claims is true."""

import importlib.util
import re
import sys
from pathlib import Path

ROOT = Path(__file__).parents[2]
spec = importlib.util.spec_from_file_location("build_docs", ROOT / "scripts/build-docs.py")
bd = importlib.util.module_from_spec(spec)
sys.modules["build_docs"] = bd
spec.loader.exec_module(bd)


def test_the_overview_is_written_for_the_site_not_lifted_from_the_readme():
    # The readme is full of raw HTML (a centred div, shield badges, a
    # details block) and Python-Markdown does not render Markdown inside
    # raw HTML, so lifting it made the page show its own source.
    page = (ROOT / "docs/overview.md").read_text()
    assert "<div align=" not in page and "<details>" not in page
    assert "[ci-shield]" not in page, "reference-style badges never resolve here"
    assert page.startswith("# POM OS")
    generated = {"index.md", "releases.md", "third-party.md"}
    for target in set(re.findall(r"\]\(([a-z-]+\.md)\)", page)) - generated:
        assert (ROOT / "docs" / target).is_file(), target
    for image in set(re.findall(r"\]\((images/[^)]+)\)", page)):
        assert (ROOT / "docs" / image).is_file(), image


def test_the_front_page_is_the_landing_template_and_everything_it_names_exists():
    index = (ROOT / "docs/index.md").read_text()
    assert "template: home.html" in index
    assert "- navigation" in index and "- toc" in index, "no sidebars on a landing page"
    nav = (ROOT / "mkdocs.yml").read_text()
    assert "custom_dir: overrides" in nav
    assert re.search(r"^\s+- [^:]+: overview\.md\s*$", nav, re.M), "the old front page stays reachable"
    template = (ROOT / "overrides/home.html").read_text()
    assert template.startswith('{% extends "main.html" %}')
    generated = {"releases/", "third-party/"}
    for target in set(re.findall(r"\{\{\s*'([^']+)'\s*\|\s*url\s*\}\}", template)):
        if target in generated:
            continue
        if target.endswith("/"):
            # A page is NAME.md, or NAME/index.md for a section such as the blog.
            page = ROOT / "docs" / (target[:-1] + ".md")
            section = ROOT / "docs" / target / "index.md"
            assert page.is_file() or section.is_file(), target
        else:
            assert (ROOT / "docs" / target).is_file(), target
    for asset in ("docs/stylesheets/home.css", "docs/javascripts/home.js", "docs/images/desktop.jpg",
                  "docs/images/desktop-dark.jpg"):
        assert (ROOT / asset).is_file(), asset


def test_the_landing_pages_groups_are_the_overviews_examples_and_nothing_ships():
    # The chooser on the front page draws the same example groups the
    # overview tables — the sample family's — in the same words. No preset
    # is offered as shipped anywhere on the site.
    template = (ROOT / "overrides/home.html").read_text()
    overview = (ROOT / "docs/overview.md").read_text()
    chips = re.findall(r'data-group="[a-z]+"[^>]*>([^<]+)</button>', template)
    assert len(chips) == 4
    for chip in chips:
        assert f"| **{chip}** |" in overview, chip
    script = (ROOT / "docs/javascripts/home.js").read_text()
    for key in re.findall(r'data-group="([a-z]+)"', template):
        assert re.search(rf"^\s+{key}: \{{", script, re.M), key
    for page in (template, overview, (ROOT / "readme.md").read_text()):
        assert "picks a preset" not in page and "| **Child** |" not in page
    assert "| **Default** (no group) |" in overview, "the strict default is documented"


def test_the_landing_page_moves_only_for_people_who_want_motion():
    css = (ROOT / "docs/stylesheets/home.css").read_text()
    js = (ROOT / "docs/javascripts/home.js").read_text()
    assert "prefers-reduced-motion: reduce" in css and "prefers-reduced-motion" in js
    # Nothing is hidden unless the script that will reveal it is running.
    assert ".ko-js .ko-reveal { opacity: 0;" in css
    assert 'classList.add("ko-js")' in (ROOT / "overrides/home.html").read_text()


def test_no_page_on_the_site_hides_markdown_inside_raw_html():
    for page in (ROOT / "docs").glob("*.md"):
        text = page.read_text()
        for opener in ("<div", "<details", "<table"):
            if opener in text:
                # Only allowed with the md_in_html marker, which is what
                # makes the content inside render.
                for line in text.splitlines():
                    if line.strip().startswith(opener):
                        assert "markdown" in line, f"{page.name}: {line.strip()[:60]}"


def test_the_releases_page_lists_every_release_newest_first():
    page = bd.releases_page([
        {"tagName": "v0.1.0-pre.2", "name": "POM OS 0.1.0-pre.2", "isPrerelease": True,
         "publishedAt": "2026-09-15T02:00:00Z", "isLatest": False, "body": "- Two"},
        {"tagName": "v0.1.0-pre.1", "name": "POM OS 0.1.0-pre.1", "isPrerelease": False,
         "publishedAt": "2026-09-14T02:00:00Z", "isLatest": True,
         "body": "- One\n\n**Promoted to the stable channel on 2026-09-14.**"},
    ])
    assert page.index("pre.2") < page.index("pre.1")
    assert "## 0.1.0-pre.1\n\n`v0.1.0-pre.1` · 2026-09-14 · **stable**" in page
    assert "## 0.1.0-pre.2\n\n`v0.1.0-pre.2` · 2026-09-15\n" in page
    assert "- Two" in page and "- One" in page


NOTES = """**Two new things and one fix.**

```sh
bootc switch ghcr.io/aareman/kosher-linux:v0.1.0-pre.055
```
Signed with cosign. Machines on **edge** pick this up on their next update; **stable** machines stay where they are until someone promotes it.

## ✨ New

- **Admin** — The sidebar is Family then Administration
- **Updates** — Checking for updates says which version you would get

## 🔧 Fixed

- **Filter** — The menu is quieted through user.cfg

Behind the scenes: five changes to the build tooling and the docs. Since **v0.1.0-pre.054**. [What works](https://pom-os.com/supported/) · [All releases](https://pom-os.com/releases/)
"""


def _release(n, body, **more):
    return {"tagName": f"v0.1.0-pre.{n:03d}", "name": f"POM OS 0.1.0-pre.{n:03d}",
            "isPrerelease": True, "publishedAt": f"2026-09-{n:02d}T02:00:00Z",
            "isLatest": False, "body": body, **more}


def test_the_boilerplate_every_release_repeats_is_said_once():
    # Each release's notes stand alone on GitHub, so each says how to
    # install it, that it is signed and where the rest are. Listed forty at
    # a time that was the same four lines forty times.
    page = bd.releases_page([_release(2, NOTES), _release(1, NOTES)])
    assert page.count("bootc switch") == 1 and page.count("cosign") == 1
    assert "[What works]" not in page and "Since **" not in page
    # One heading per release, and the kinds ride on the lines instead of
    # being headings that flood the table of contents.
    headings = re.findall(r"^#+ .*$", page, re.M)
    assert headings == ["# Releases", "## 0.1.0-pre.002", "## 0.1.0-pre.001"]
    assert "- ✨ **Admin** — The sidebar is Family then Administration" in page
    assert "- 🔧 **Filter** — The menu is quieted through user.cfg" in page
    assert "*Behind the scenes: five changes to the build tooling and the docs.*" in page
    assert "Two new things and one fix" not in page, "the list says it"


OLD_NOTES = """## What changed since v0.1.0-pre.011

- Package managers trust the filter's certificate

## What this build is

- **No new OS image.** Nothing in this commit reaches the image, so machines stay on the image from the previous version.
- An installer ISO is built locally with `just release-iso`.

## What is supported

Browsers, Flatpak apps, and the developer tools all work on a filtered account.

> This release was renamed from `v0.1.0-pre.12` to `v0.1.0-pre.012`.
"""


def test_the_older_notes_are_flattened_the_same_way():
    page = bd.releases_page([_release(12, OLD_NOTES)])
    assert "- Package managers trust the filter's certificate" in page
    assert "`v0.1.0-pre.012` · 2026-09-12 · no new image" in page
    assert "What is supported" not in page and "Flatpak apps" not in page
    assert "renamed" not in page and "What this build is" not in page


def test_a_build_that_changes_nothing_says_so_in_one_line():
    body = ("**Nothing on a POM OS machine changes in this build.**\n\n"
            "Behind the scenes: two changes to the docs. Since **v0.1.0-pre.001**.")
    page = bd.releases_page([_release(2, body)])
    assert "Nothing on a POM OS machine changes in this build." in page
    assert "*Behind the scenes: two changes to the docs.*" in page


def test_older_releases_collapse_to_a_table():
    found = [_release(n, NOTES) for n in range(20, 0, -1)]
    found[-1]["body"] += "\n\n**Promoted to the stable channel on 2026-09-14.**"
    page = bd.releases_page(found)
    assert page.count("\n## ") == bd.DETAILED + 1  # the newest in full, then the table
    assert "## Earlier releases" in page
    rows = [line for line in page.splitlines() if line.startswith("| `v")]
    assert len(rows) == 20 - bd.DETAILED
    assert rows[0].startswith("| `v0.1.0-pre.008` | 2026-09-08 | ✨ **Admin** — The sidebar")
    assert "and 2 more" in rows[0]
    assert "| `v0.1.0-pre.001` **stable** |" in page


def test_every_page_in_the_nav_exists():
    import tomllib  # noqa: F401  (stdlib presence check; mkdocs.yml is yaml)

    nav = (ROOT / "mkdocs.yml").read_text()
    for target in set(re.findall(r":\s*([a-z-]+\.md)\s*$", nav, re.M)):
        if target in ("index.md", "releases.md", "third-party.md"):
            continue  # generated at build
        assert (ROOT / "docs" / target).is_file(), target


def test_the_supported_page_matches_what_the_image_actually_sets():
    supported = (ROOT / "docs/supported.md").read_text()
    profile = (ROOT / "os-image/files/etc/profile.d/kosher-ca.sh").read_text()
    for var in re.findall(r"`([A-Z_]{6,})[`=]", supported):
        if var in ("JAVA_TOOL_OPTIONS",):
            continue  # named as deliberately not set
        assert var in profile, f"{var} is claimed on the supported page but not set"
    from kosherd.policy import DEVELOPER_REGISTRIES

    for domain in ("registry.npmjs.org", "pypi.org", "rubygems.org", "crates.io",
                   "deno.land", "proxy.golang.org", "astral.sh", "bun.sh",
                   "cache.nixos.org", "devenv.cachix.org", "search.devbox.sh"):
        assert domain in supported and domain in DEVELOPER_REGISTRIES, domain


def test_generate_runs_offline(tmp_path, monkeypatch):
    # Without gh the releases page still gets written, from local tags.
    monkeypatch.setattr(bd, "releases_from_github", lambda: None)
    monkeypatch.setattr(bd, "DOCS", tmp_path)
    (tmp_path / "images").mkdir()
    bd.generate()
    assert (tmp_path / "releases.md").read_text().startswith("# Releases")
    assert (tmp_path / "third-party.md").is_file()
    assert not (tmp_path / "index.md").exists(), "the front page is written, not generated"


def test_the_diagram_is_handed_to_the_theme_to_draw():
    nav = (ROOT / "mkdocs.yml").read_text()
    assert "name: mermaid" in nav and "fence_code_format" in nav
    # The diagram lives on the architecture page alone; the overview links to it.
    assert "```mermaid" in (ROOT / "docs/architecture.md").read_text()
    assert "```mermaid" not in (ROOT / "docs/overview.md").read_text()


def test_the_releases_page_sorts_by_date_whatever_order_github_gives():
    # GitHub compares the tag as text, which listed pre.9 above pre.13.
    out_of_order = [
        {"tagName": "v0.1.0-pre.9", "name": "old", "publishedAt": "2026-09-15T02:00:00Z",
         "isPrerelease": True, "isLatest": False, "body": ""},
        {"tagName": "v0.1.0-pre.013", "name": "new", "publishedAt": "2026-09-15T15:00:00Z",
         "isPrerelease": True, "isLatest": False, "body": ""},
    ]
    assert [r["name"] for r in bd.newest_first(out_of_order)] == ["new", "old"]
    page = bd.releases_page(out_of_order)
    assert page.index("new") < page.index("old")



def test_the_site_wears_the_products_own_colours():
    # Sampled from branding/wallpapers/pair.jpg, not a stock Material palette, so
    # the site, the desktop and the boot splash read as one product.
    css = (ROOT / "docs/stylesheets/brand.css").read_text()
    for value in ("#fff8f2", "#34192a", "#a61743", "#291120", "#ff96af"):
        assert value in css, value
    for scheme in ('[data-md-color-scheme="default"]', '[data-md-color-scheme="slate"]'):
        assert scheme in css, scheme
    nav = (ROOT / "mkdocs.yml").read_text()
    assert "stylesheets/brand.css" in nav
    assert "primary: custom" in nav and "indigo" not in nav


def test_the_cream_is_the_artworks_cream():
    from PIL import Image

    wallpaper = Image.open(ROOT / "branding/wallpapers/pair.jpg").convert("RGB")
    wallpaper.thumbnail((80, 80))
    lights = [p for p in wallpaper.getdata() if min(p) > 200]
    assert lights, "the artwork is a warm still life"
    # Its paper is warm: more red than blue, which is what #fff8f2 is too.
    average = tuple(sum(c[i] for c in lights) / len(lights) for i in range(3))
    assert average[0] > average[2], "warm, not a cool grey"


def test_release_headings_remain_short_across_the_rename():
    for product in ("KosherOS", "POM OS"):
        assert bd.version_of({"name": f"{product} 0.29.3"}) == "0.29.3"


def test_a_release_with_news_lists_the_news_and_leaves_the_rest_folded():
    body = ("### Sign in to hotel Wi-Fi\n\nA small window opens.\n\n"
            "Find it in POM OS Admin: Protection.\n\n### Charts\n\nSee each day.\n\n"
            "<details>\n<summary>One smaller change</summary>\n\n- A fix nobody needs here\n\n</details>\n\n"
            "[Every change since 0.29.3](https://example.test)\n")
    parts = bd.digest(body)
    assert parts["bullets"] == [
        ("✨", "**Sign in to hotel Wi-Fi.** A small window opens. Find it in POM OS Admin: Protection."),
        ("✨", "**Charts.** See each day.")]
    assert parts["notes"] == []


def test_installer_links_are_bound_to_the_stable_version_and_checksum():
    from types import SimpleNamespace

    spec = importlib.util.spec_from_file_location("site_installer", ROOT / "scripts/site_installer.py")
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    sha = "b" * 64
    url = f"{hook.PUBLIC}/releases/v1.2.3/{sha}/POM-OS-1.2.3-x86_64.iso"
    info = dict(version="v1.2.3", sha256=sha, url=url, bytes=123456)
    for change in (dict(version="v1.2.4"), dict(sha256="a" * 64), dict(bytes=-1),
                   dict(url=url + "?redirect"), dict(url=url.replace(hook.PUBLIC, "https://example.org"))):
        assert hook.installer(info | change) is None
    page = SimpleNamespace(file=SimpleNamespace(src_uri="install.md"))
    config = SimpleNamespace(extra={"installer": hook.installer(info)})
    source = (ROOT / "docs/install.md").read_text()
    html = hook.on_page_markdown(source, page, config)
    assert url in html and f"`{sha}`" in html
    assert "/releases/download/v1.2.3/SHA256SUMS.bundle" in html
    config.extra["installer"] = None
    assert "No stable ISO" in hook.on_page_markdown(source, page, config)


def test_home_screens_have_matching_full_size_images_in_both_themes():
    from PIL import Image

    template = (ROOT / "overrides/home.html").read_text()
    screens = re.findall(r'<a class="ko-zoom".*?</a>', template, re.S)
    assert len(screens) == 5
    for screen in screens:
        light, dark, preview = re.findall(r"'(images/[^']+)'", screen)
        assert light == preview and dark != light
        width, height = re.search(r'width="(\d+)" height="(\d+)"', screen).groups()
        for source in (light, dark):
            with Image.open(ROOT / "docs" / source) as image:
                assert image.size == (int(width), int(height))


def test_edge_entry_matches_immutable_version_checksum_and_signature():
    sha = "b" * 64
    url = f"https://downloads.pom-os.com/edge/v1.2.3/{sha}/POM-OS-Edge-1.2.3-x86_64.iso"
    body = f"- A change\n<!-- edge-installer -->\n### [Download the Edge x86_64 ISO]({url})\nSHA-256: {sha}\n"
    entry = dict(tagName="edge-v1.2.3", name="POM OS Edge 1.2.3", body=body, isPrerelease=True)
    page = bd.releases_page([entry])
    assert "## Edge 1.2.3" in page and "- A change" in page
    assert page.count(url) == 1 and f"`{sha}`" in page
    assert "/releases/download/edge-v1.2.3/SHA256SUMS.bundle" in page
    for change in (dict(tagName="edge-v1.2.4"), dict(isPrerelease=False),
                   dict(body=body.replace(sha, "a" * 64, 1)),
                   dict(body=body.replace("downloads.pom-os.com", "example.org"))):
        assert not bd.edge_download(entry | change)


def test_docs_load_every_public_page_and_skip_drafts(monkeypatch):
    import json
    from types import SimpleNamespace

    item = dict(tag_name="edge-v1.2.3", draft=False, prerelease=True,
                name="POM OS Edge 1.2.3", body="New", published_at="2026-12-17")
    data = [[item, dict(draft=True)], [item | {"tag_name": "v1.2.2", "prerelease": False}]]

    def run(command, **kwargs):
        assert "--paginate" in command and "--slurp" in command
        return SimpleNamespace(stdout=json.dumps(data))

    monkeypatch.setattr(bd.subprocess, "run", run)
    assert [r["tagName"] for r in bd.releases_from_github()] == ["edge-v1.2.3", "v1.2.2"]


def test_edge_installer_requires_its_exact_version_channel_and_hash(monkeypatch):
    from types import SimpleNamespace

    spec = importlib.util.spec_from_file_location("site_installer", ROOT / "scripts/site_installer.py")
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    sha = "a" * 64
    url = f"{hook.PUBLIC}/edge/v1.2.3/{sha}/POM-OS-Edge-1.2.3-x86_64.iso"
    info = dict(version="v1.2.3", sha256=sha, url=url, bytes=5370544128)
    assert hook.installer(info) is None
    for wrong in (url.replace("1.2.3-x", "1.2.4-x"), url.replace(sha, "b" * 64),
                  url.replace("/edge/", "/releases/"), url.replace(hook.PUBLIC, "https://example.org")):
        assert hook.installer(info | {"url": wrong}, edge=True) is None
    edge = hook.installer(info, edge=True)
    stable_url = f"{hook.PUBLIC}/releases/v1.2.3/{sha}/POM-OS-1.2.3-x86_64.iso"
    stable = hook.installer(info | {"url": stable_url})
    page = SimpleNamespace(file=SimpleNamespace(src_uri="install.md"))
    source = (ROOT / "docs/install.md").read_text()
    for available in (None, stable):
        monkeypatch.setattr(hook, "published", lambda edge=False: available if not edge else hook.installer(info, edge=True))
        config = hook.on_config(SimpleNamespace(extra={}))
        assert config.extra == {"installer": available, "edge_installer": edge}
        rendered = hook.on_page_markdown(source, page, config)
        assert "Download Edge v1.2.3 ISO" in rendered and url in rendered
        assert "5.37 GB" in rendered and "No stable ISO" not in rendered
        assert "/download/edge-v1.2.3/SHA256SUMS.bundle" in rendered
        if available:
            assert rendered.index(stable_url) < rendered.index(url)
