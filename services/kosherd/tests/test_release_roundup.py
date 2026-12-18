"""The weekly release on GitHub, written to be read.

It leads with the news files Admin shows under What's new and folds the small
fixes away. Whole paragraphs used to become headings, every change was listed,
and weeks with nothing to say were published (#357).
"""

import importlib.util
import sys
from repo_paths import REPO_ROOT as ROOT



def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


rn = _load("release_notes_roundup", "scripts/release-notes.py")

NOTE_1P = """Closes #234

## Release note
**New** — 1Password's SSH agent and its op command work with the app.
Install 1Password and 1Password CLI from the Store, then turn on the
integration under Settings → Developer.
**What's different:** 1Password comes from the Store's Nix shelf; the Flatpak cannot use the SSH agent.

## What changes
technical details nobody reads in the release
"""

NOTE_FIX = """## Release note
**Fix**: The Store no longer jumps in width while an app installs.
"""

TEMPLATE_UNTOUCHED = (ROOT / ".github/pull_request_template.md").read_text()


def test_a_release_note_is_read_from_its_section():
    note = rn.release_note(NOTE_1P)
    assert note["kind"] == "feat"
    assert note["headline"] == "1Password's SSH agent and its op command work with the app"
    assert note["text"].startswith("Install 1Password")
    assert "technical details" not in note["text"], "the next section is not the note"
    assert note["different"].startswith("1Password comes from")
    assert rn.release_note(NOTE_FIX)["kind"] == "fix"


def test_the_templates_example_is_never_taken_for_a_note():
    # Its guidance and example sit in an HTML comment.
    assert rn.release_note(TEMPLATE_UNTOUCHED) is None
    assert rn.release_note("no section here") is None


def _fake(monkeypatch, commits, prs):
    """commits: (sha, subject, files); prs: number -> (title, body);
    each commit's pull request is the number at its subject's end."""
    monkeypatch.setattr(rn, "range_commits", lambda prev, sha: commits)

    def find(sha):
        subject = next(s for c, s, _f in commits if c == sha)
        m = rn.PR_NUMBER.search(subject)
        return int(m.group(1)) if m else None

    def fetch(number):
        title, body = prs[number]
        return {"title": title, "body": body,
                "url": f"https://github.com/aareman/pom-os/pull/{number}"}

    return fetch, find


WEEK = [
    ("a1", "1Password from nixpkgs (#235)", ["kosherd/src/kosherd/onepassword.py"]),
    ("a2", "Calmer sites (#232)", ["services/mitm/kosher_calm.js"]),
    ("a3", "Store: keep the width (#236)", ["store-app/src/kosherstore/app.py"]),
    ("a4", "A merge train (#241)", [".github/workflows/merge-train.yml"]),
]
PRS = {
    235: ("1Password from nixpkgs", NOTE_1P),
    232: ("Calmer versions of the addictive sites", "## Release note\n**New** — Feeds on x.com and reddit end.\n"
                                                    "Turn it on under Extras.\n"),
    236: ("Store: keep the width", NOTE_FIX),
    241: ("A merge train", "no note: CI"),
}


def _news(source="# Feeds that end\npr: 232\n\nFeeds stop after a while.\n\nWhere: Websites"):
    return lambda previous, sha: [rn.news_tool.parse("2026-12-01-feeds.md", source)]


def test_a_release_leads_with_the_news_and_folds_the_rest(monkeypatch):
    fetch, find = _fake(monkeypatch, WEEK, PRS)
    text = rn.roundup_notes("0.24.0", "v0.23.20", "abc", "ghcr.io/aareman/kosher-linux", "yes",
                            fetch=fetch, find=find, news=_news())
    assert text.startswith("### Feeds that end\n\nFeeds stop after a while.\n\n"
                           "Find it in POM OS Admin: Websites.\n")
    top, folded = text.split("<details>", 1)
    assert "bootc" not in top and "#232" not in top and "- " not in top
    assert "<summary>Two smaller changes</summary>" in folded
    assert "x.com" not in folded, "its news file already told it"
    assert "- The Store no longer jumps in width while an app installs ([#236]" in folded
    assert "bootc switch ghcr.io/aareman/kosher-linux:v0.24.0" in folded
    assert "merge train" not in text.lower() and "Behind the scenes" not in text
    assert "compare/v0.23.20...v0.24.0" in text


def test_a_paragraph_on_the_notes_first_line_is_one_short_line():
    long = ("The Usage page in POM OS Admin now shows charts. For the week and the month you "
            "can see how much was loaded each day")
    assert rn.short(long) == "The Usage page in POM OS Admin now shows charts"
    assert rn.short("**New for developers:** POM OS tests itself.") == "POM OS tests itself"
    cut = rn.short("word " * 60)
    assert len(cut) <= 141 and cut.endswith("…")


def test_news_is_what_was_added_since_and_not_already_out(tmp_path, monkeypatch):
    import subprocess

    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.test", *args],
                       cwd=tmp_path, check=True, capture_output=True)

    monkeypatch.setattr(rn, "run", lambda *a: subprocess.run(
        ["git", *a], cwd=tmp_path, check=True, capture_output=True, text=True).stdout)
    folder = tmp_path / rn.OLD_NEWS_PATH
    folder.mkdir(parents=True)
    git("init", "-q")
    (folder / "2026-01-01-old.md").write_text("# Old\n\nText.")
    git("add", "."); git("commit", "-qm", "a"); git("tag", "v1")  # noqa: E702
    assert rn.news_since("v1", "HEAD") == []
    target = tmp_path / rn.NEWS_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    folder.rename(target)
    folder = target
    git("add", ".")
    git("commit", "-qm", "Move the service")
    assert rn.news_since("v1", "HEAD") == []
    (folder / "2026-01-01-old.md").write_text("# Old\n\nReworded.")
    (folder / "2026-01-02-new.md").write_text("# New\n\nText.")
    (folder / "2026-01-03-backfill.md").write_text("# Back\nreleased: 0.1.0\n\nText.")
    (folder / "README.md").write_text("not news")
    git("add", "."); git("commit", "-qm", "b")  # noqa: E702
    assert [item.title for item in rn.news_since("v1", "HEAD")] == ["New"]


def test_a_pull_request_without_a_note_falls_back_to_its_commits(monkeypatch):
    # A batch of small fixes is several things, not one; a "(#N)" that is
    # an issue's number is resolved to the pull request through GitHub.
    commits = [("b1", "A tried build says when it is ready (#237)", ["kosherd/src/kosherd/daemon.py"]),
               ("b2", "keyd: the same per-app keys are not sent again (#239)", ["kosherd/src/kosherd/keyboard.py"])]
    monkeypatch.setattr(rn, "range_commits", lambda prev, sha: commits)
    found, quiet = rn.entries("v1", "v2", fetch=lambda n: {"title": "Small fixes", "body": "",
                                                           "url": f"u/{n}"},
                              find=lambda sha: 238)
    assert [e["headline"] for e in found] == [
        "A tried build says when it is ready", "The same per-app keys are not sent again"]
    assert {e["number"] for e in found} == {238}
    assert quiet == []


def test_the_weekly_workflow_and_the_per_merge_tag():
    import yaml

    wf = yaml.safe_load((ROOT / ".github/workflows/roundup.yml").read_text())
    triggers = wf.get(True) or wf.get("on")
    assert "schedule" in triggers and "workflow_dispatch" in triggers
    steps = "\n".join(s.get("run", "") for s in wf["jobs"]["roundup"]["steps"])
    assert "publish-releases.py --roundup" in steps
    ci = (ROOT / ".github/workflows/ci.yml").read_text()
    assert "--no-release" in ci, "a merge is tagged and signed, released weekly"


def test_the_roundup_releases_the_newest_version_since_the_last_release(monkeypatch, tmp_path):
    pr = _load("publish_releases_roundup", "scripts/publish-releases.py")
    monkeypatch.setattr(pr, "version_tags", lambda cwd=None: {"v0.23.20": "c20", "v0.23.25": "c25",
                                                              "v0.23.26": "c26"})
    monkeypatch.setattr(pr, "released_tags", lambda: {"v0.23.20"})
    monkeypatch.setattr(pr, "image_exists", lambda image, tag: True)
    made = []
    monkeypatch.setattr(pr, "create_release",
                        lambda tag, version, notes, latest, sleep=None: made.append((tag, latest,
                                                                                     notes.read_text())))
    seen = []
    assert pr.roundup("img", workdir=tmp_path, news=lambda *a: False) is None, "no news, no release"
    assert made == []
    tag = pr.roundup("img", workdir=tmp_path, news=lambda *a: True,
                     notes=lambda newest, previous, sha, built: seen.append((newest, previous, sha, built))
                     or "notes\n")
    assert tag == "v0.23.26"
    assert seen == [("v0.23.26", "v0.23.20", "c26", "yes")], "since the last release, not the last tag"
    assert made == [("v0.23.26", True, "notes\n")]
    # Released already: nothing to do.
    monkeypatch.setattr(pr, "released_tags", lambda: {"v0.23.26"})
    assert pr.roundup("img", workdir=tmp_path, news=lambda *a: True, notes=lambda *a: "x") is None
