"""What is new in KosherOS: one short file per change worth telling about.

The files are data/news/DATE-NAME.md, shipped in the image, so What's new in
KosherOS Admin reads them with no internet. scripts/release-notes.py writes
the weekly GitHub release from the same files, so both say the same thing.

    # Sign in to hotel and airport Wi-Fi
    pr: 353

    Two or three short sentences for the person using the computer.

    Where: Protection

`pr`, `released` (the version an older item came out in) and "Where:" are
optional. An item's id is its file name; "seen" is a set of ids, so it does
not matter in which order changes were merged.
"""

from __future__ import annotations

import datetime
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

NEWS_DIR = Path(__file__).parent / "data" / "news"
FILE_NAME = re.compile(r"^(\d{4}-\d{2}-\d{2})-[a-z0-9-]+\.md$")
FIELD = re.compile(r"^(pr|released):\s*(\S+)\s*$")
# With nothing remembered, only this much counts as new: somebody opening
# the page for the first time has not missed a year of news.
FIRST_LOOK_DAYS = 30


@dataclass(frozen=True)
class Item:
    id: str
    date: str
    title: str
    text: str
    where: str = ""
    pr: int | None = None
    released: str = ""


def parse(name: str, source: str) -> Item:
    """One news file. ValueError says what is wrong with it."""
    named = FILE_NAME.match(name)
    if not named:
        raise ValueError(f"{name}: name it YYYY-MM-DD-what-it-is.md")
    datetime.date.fromisoformat(named.group(1))
    lines = source.strip().splitlines()
    if not lines or not lines[0].startswith("# "):
        raise ValueError(f"{name}: the first line is the title, '# Title'")
    fields, where, body = {}, "", []
    for line in lines[1:]:
        field = FIELD.match(line)
        if field and not any(body):
            fields[field.group(1)] = field.group(2)
        elif line.startswith("Where:"):
            where = line.removeprefix("Where:").strip()
        else:
            body.append(line.strip())
    text = re.sub(r"\n{2,}", "\n\n", "\n".join(body)).strip()
    text = re.sub(r"(?<!\n)\n(?!\n)", " ", text)
    if not text:
        raise ValueError(f"{name}: say what it means in a sentence or two")
    return Item(id=name.removesuffix(".md"), date=named.group(1), title=lines[0][2:].strip(),
                text=text, where=where, pr=int(fields["pr"]) if "pr" in fields else None,
                released=fields.get("released", ""))


def load(folder: Path = NEWS_DIR) -> list[Item]:
    """Every item, newest first. A file that cannot be read is left out: the
    tests refuse it before it ships, and a page must not fail over it."""
    found = []
    for path in folder.glob("*.md"):
        try:
            found.append(parse(path.name, path.read_text()))
        except (OSError, ValueError):
            continue
    return sorted(found, key=lambda item: item.id, reverse=True)


# -- what this person has seen ---------------------------------------------------

def state_path(name: str) -> Path:
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return Path(base) / "kosheros" / name


SEEN = "news-seen"  # looked at in Admin
TOLD = "news-told"  # named in the notice after an update


def recall(name: str) -> set[str] | None:
    """The ids remembered, or None when nothing was ever remembered."""
    try:
        return set(json.loads(state_path(name).read_text()))
    except (OSError, ValueError, TypeError):
        return None


def remember(name: str, items: list[Item]) -> None:
    """A file that cannot be written costs a repeated badge, never an error."""
    path = state_path(name)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(sorted(item.id for item in items)))
        os.replace(tmp, path)
    except OSError:
        pass


def unseen(items: list[Item], today: datetime.date | None = None) -> list[Item]:
    seen = recall(SEEN)
    if seen is not None:
        return [item for item in items if item.id not in seen]
    start = (today or datetime.date.today()) - datetime.timedelta(days=FIRST_LOOK_DAYS)
    return [item for item in items if item.date >= start.isoformat()]
