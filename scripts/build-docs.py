#!/usr/bin/env python3
"""Assemble the docs site's generated pages, then (optionally) build it.

    scripts/build-docs.py            # write docs/index.md, docs/releases.md, copy the logo
    scripts/build-docs.py --build    # ...and run mkdocs build
    scripts/build-docs.py --serve    # ...and run mkdocs serve, on port 8010 (KOSHER_DOCS_PORT)

Two pages are generated rather than written:

The front page is NOT generated: `docs/index.md` is written for the site.
It used to be the readme with its links rewritten, and that came out
broken — the readme is full of raw HTML (a centred div, badges, a details
block) and Python-Markdown does not render Markdown inside raw HTML, so
the front page showed its own source. The readme is for GitHub; the front
page is for the site.

- `docs/third-party.md` is a copy of the repo-root THIRD-PARTY.md.
- `docs/releases.md` is every GitHub release, newest first. The newest are
  listed in full — flattened, so the page has one heading per release and
  says the install and signing boilerplate once — and older ones are a
  table row each (see `digest`).
  In CI it comes from the GitHub API (`gh`); offline it falls back to the
  version tags in the local repository, so a local preview still has a
  page there.

Both are ignored by git; the site is rebuilt by the docs job in
.github/workflows/ci.yml, in the same run that publishes the release.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
REPO = "aareman/pom-os"


def releases_from_github() -> list[dict] | None:
    # Fetch notes with each page. One call per release gets expensive once
    # every successful Edge build has its own entry.
    try:
        out = subprocess.run(
            ["gh", "api", "--paginate", "--slurp", f"repos/{REPO}/releases?per_page=100"],
            check=True, capture_output=True, text=True).stdout
    except (OSError, subprocess.CalledProcessError):
        if os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("GH_TOKEN"):
            raise  # Never replace the live release history with a shallow checkout.
        return None
    return [{"tagName": r["tag_name"], "name": r["name"], "body": r["body"] or "",
             "isPrerelease": r["prerelease"], "publishedAt": r["published_at"]}
            for page in json.loads(out) for r in page if not r["draft"]]


def releases_from_git() -> list[dict]:
    """Offline stand-in: every v* tag, with the commit subjects since the tag before."""
    try:
        tags = subprocess.run(["git", "tag", "--list", "v*", "--sort=-creatordate"],
                              check=True, capture_output=True, text=True, cwd=ROOT
                              ).stdout.split()
    except (OSError, subprocess.CalledProcessError):
        return []
    found = []
    for i, tag in enumerate(tags):
        prev = tags[i + 1] if i + 1 < len(tags) else None
        span = f"{prev}..{tag}" if prev else tag
        log = subprocess.run(["git", "log", "--format=- %s", span], check=True,
                             capture_output=True, text=True, cwd=ROOT).stdout.strip()
        found.append({"tagName": tag, "name": f"POM OS {tag[1:]}",
                      "isPrerelease": "-pre." in tag, "publishedAt": "", "isLatest": False,
                      "body": log or "(no commits recorded locally)"})
    return found


def newest_first(found: list[dict]) -> list[dict]:
    """Sort by when each was published, not by what GitHub hands back.

    GitHub orders releases by comparing the tag as TEXT, which put
    "pre.9" above "pre.13" in the old numbering and will put "0.9.0" above
    "0.10.0" in this one. Sorting by date sidesteps the question entirely.
    """
    return sorted(found, key=lambda r: (r.get("publishedAt") or "", r.get("tagName") or ""),
                  reverse=True)


DETAILED = 12  # releases shown in full; the rest are one table row each
GITHUB_RELEASES = f"https://github.com/{REPO}/releases"

# What the kinds inside a release's notes are called, and the marker each
# line gets instead of a heading. A heading inside a release would sit in
# the page's table of contents beside the releases themselves — forty
# releases became a hundred and sixty entries — so the kind rides on the
# line. An empty marker is a plain change.
KINDS = (("new", "✨"), ("fix", "🔧"), ("what changed", ""), ("changed", "🔁"),
         ("behind the scenes", "🧹"))
# Sections the older notes carried that say the same thing in every
# release: how the build is installed, what works on a filtered account.
DROPPED_SECTIONS = ("what this build is", "what is supported", "no new image")
# Lines every release repeats because its notes stand alone on GitHub.
# On a page of many releases they are said once, at the top.
NOISE = ("Signed with cosign", "Since **", "[What works]", "No new image:",
         "Nothing in this version reaches", "An installer ISO is built",
         "[Every change since", "Promoted to the stable channel", "**Full changelog**",
         "already have it, or will at their next update", "🤖 Generated with")


def digest(body: str) -> dict:
    """One release's notes reduced to what belongs on a page of many.

    Each release's notes are written to be read alone on GitHub, so they
    say how to install the build, that it is signed, where the other
    releases are, and they sort the changes under headings. Listed forty
    at a time that is the same four lines forty times and a table of
    contents nobody can use. This keeps the changes (each with a marker
    for its kind), the housekeeping count, a warning such as a failed
    image, and whether the build reached the OS image; it drops the rest.
    """
    out = {"headline": "", "bullets": [], "quiet": None, "notes": [], "no_image": False}
    marker, keep, in_code, quiet_lines, folded, title = "", True, False, 0, False, ""
    for raw in (body or "").splitlines():
        line = raw.strip()
        if line.startswith("```"):
            in_code = not in_code
            continue
        if in_code or not line or line.startswith(">"):
            continue  # the install command; the renaming note old releases carry
        if re.match(r"</?(details|summary)", line):
            # The small fixes and the install command are folded on GitHub
            # and left there: this page is the news.
            folded = not line.startswith("</details")
            continue
        if folded:
            continue
        item = re.match(r"###\s+(.*)", line)
        if item:
            title = item.group(1)  # a piece of news: its first paragraph follows
            out["bullets"].append(("✨", f"**{title}.**"))
            continue
        if title and not line.startswith(("#", "-", "*", "[")):
            out["bullets"][-1] = ("✨", f"{out['bullets'][-1][1]} {line}")
            continue
        heading = re.match(r"#+\s*(.*)", line)
        if heading:
            title = ""
            section = re.sub(r"[^\w ]", "", heading.group(1)).strip().lower()
            keep = not any(dropped in section for dropped in DROPPED_SECTIONS)
            out["no_image"] = out["no_image"] or "no new image" in section
            marker = next((m for name, m in KINDS if name in section), "")
            continue
        if "no new image" in line.lower() or "no new os image" in line.lower():
            out["no_image"] = True
        said = re.search(r"Behind the scenes: [^.]+\.", line)
        if said:
            out["quiet"] = said.group(0)
            continue
        if any(noise in line for noise in NOISE) or not keep:
            continue
        bullet = re.match(r"[-*]\s+(.*)", line)
        if bullet and marker == "🧹":
            quiet_lines += 1  # housekeeping is a count, not a list
            continue
        if bullet:
            out["bullets"].append((marker, bullet.group(1).strip()))
            continue
        lone = re.match(r"([✨🔧🔁])\s+(.*)", line)
        if lone:
            out["bullets"].append((lone.group(1), lone.group(2).strip()))
            continue
        if re.fullmatch(r"\*\*[^*]+\*\*", line) and not out["headline"] and not out["bullets"]:
            out["headline"] = line.strip("*")
            continue
        out["notes"].append(line)
    if quiet_lines and not out["quiet"]:
        out["quiet"] = f"Behind the scenes: {quiet_lines} change{'s' if quiet_lines != 1 else ''}."
    return out


def version_of(release: dict) -> str:
    """'0.1.0-pre.057' — the heading, short enough for a table of contents."""
    name = release.get("name") or ""
    for prefix in ("POM OS ", "KosherOS "):
        if name.startswith(prefix):
            return name[len(prefix):]
    tag = release.get("tagName") or name
    return tag[1:] if tag.startswith("v") else tag


def is_stable(release: dict) -> bool:
    """Somebody promoted it (release-stable.yml says so in the notes).
    GitHub's own "latest" mark goes to every weekly release."""
    return "Promoted to the stable channel" in (release.get("body") or "")


def _cell(text: str) -> str:
    return text.replace("|", "\\|")


def edge_download(release: dict) -> list[str]:
    """Only link an immutable ISO with the same version and hash as the notes."""
    tag = release["tagName"]
    match = re.fullmatch(r"edge-v([0-9]+\.[0-9]+\.[0-9]+)", tag)
    if not match or not release.get("isPrerelease"):
        return []
    version = match[1]
    body = release.get("body") or ""
    body = body.split("<!-- edge-installer -->")[-1].replace("\r\n", "\n")
    checksum = re.search(r"^SHA-256: ([0-9a-f]{64})$", body, re.MULTILINE)
    if not checksum:
        return []
    sha = checksum[1]
    url = f"https://downloads.pom-os.com/edge/v{version}/{sha}/POM-OS-Edge-{version}-x86_64.iso"
    if f"]({url})" not in body:
        return []
    assets = f"{GITHUB_RELEASES}/download/{tag}"
    return [f"[Download Edge ISO (x86_64)]({url}) · [Checksum]({assets}/SHA256SUMS) · "
            f"[Signature]({assets}/SHA256SUMS.bundle) · [Verify](install.md#verify-the-download)",
            "", f"SHA-256 `{sha}`", ""]


def releases_page(found: list[dict]) -> str:
    found = newest_first(found)
    lines = ["# Releases", "",
             "New images are built for the **edge** channel. Test on a spare computer. Installing erases the "
             "selected disk. **Stable** changes only after hardware testing and manual "
             "promotion. See [deployment](deployment.md) for channel details.", "",
             "To pin an image signed with cosign, replace VERSION in "
             "`bootc switch ghcr.io/aareman/kosher-linux:vVERSION` with its version number.", "",
             f"The newest releases appear in full, followed by a table of older releases. "
             f"Read all notes on [GitHub]({GITHUB_RELEASES}).", ""]
    if not found:
        lines += ["_No releases yet._"]
    for release in found[:DETAILED]:
        parts = digest((release.get("body") or "").partition("<!-- edge-installer -->")[0])
        when = (release.get("publishedAt") or "")[:10]
        meta = [f"`{release['tagName']}`", when,
                "**stable**" if is_stable(release) else "",
                "no new image" if parts["no_image"] else ""]
        if release["tagName"].startswith("edge-v"):
            meta.append(f"[Testing prerelease]({GITHUB_RELEASES}/tag/{release['tagName']})")
        lines += [f"## {version_of(release)}", "", " · ".join(m for m in meta if m), ""]
        lines += edge_download(release)
        if parts["bullets"]:
            lines += [f"- {marker} {text}".replace("-  ", "- ", 1)
                      for marker, text in parts["bullets"]]
            lines.append("")
        elif parts["headline"]:
            lines += [parts["headline"], ""]
        for note in parts["notes"]:
            lines += [note, ""]
        if parts["quiet"]:
            lines += [f"*{parts['quiet']}*", ""]
    older = found[DETAILED:]
    if older:
        lines += ["## Earlier releases", "", "| Version | Date | What changed |",
                  "|---|---|---|"]
        for release in older:
            parts = digest((release.get("body") or "").partition("<!-- edge-installer -->")[0])
            when = (release.get("publishedAt") or "")[:10]
            if parts["bullets"]:
                marker, text = parts["bullets"][0]
                summary = f"{marker} {text}".strip()
                if len(parts["bullets"]) > 1:
                    summary += f" · and {len(parts['bullets']) - 1} more"
            elif parts["headline"]:
                summary = parts["headline"]
            elif parts["quiet"]:
                summary = "Behind the scenes only"
            else:
                summary = "—"
            version = f"`{release['tagName']}`"
            if release["tagName"].startswith("edge-v"):
                version = f"[{version}]({GITHUB_RELEASES}/tag/{release['tagName']})"
            if is_stable(release):
                version += " **stable**"
            lines.append(f"| {version} | {when} | {_cell(summary)} |")
        lines.append("")
    return "\n".join(lines)


def generate() -> None:
    (DOCS / "images").mkdir(exist_ok=True)
    shutil.copy(ROOT / "branding/logo.png", DOCS / "images/logo.png")
    # The third-party notices live at the repo root, where licences are
    # looked for; the site gets a copy.
    (DOCS / "third-party.md").write_text((ROOT / "THIRD-PARTY.md").read_text())
    found = releases_from_github()
    source = "GitHub"
    if found is None:
        found = releases_from_git()
        source = "local git tags"
    (DOCS / "releases.md").write_text(releases_page(found))
    print(f"docs/releases.md and docs/third-party.md written "
          f"({len(found)} releases, from {source})")


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    generate()
    if "--build" in args:
        return subprocess.run(["mkdocs", "build", "--strict"], cwd=ROOT).returncode
    if "--serve" in args:
        # A port of its own: mkdocs' default, 8000, is the portal's
        # (`just portal-run`), and whichever started second died in a
        # traceback. The same goes for a second preview, so that one says
        # where the first is instead.
        port = int(os.environ.get("KOSHER_DOCS_PORT", "8010"))
        url = f"http://127.0.0.1:{port}/"
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                print(f"Port {port} is in use; if that is the docs preview, it is at {url}")
                return 1
        return subprocess.run(["mkdocs", "serve", "-a", f"127.0.0.1:{port}"],
                              cwd=ROOT).returncode
    return 0


if __name__ == "__main__":
    sys.exit(main())
