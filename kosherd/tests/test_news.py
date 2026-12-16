"""What's new: the files, what counts as new, and the notice after an update."""

import datetime

import pytest

from kosherd import news, updatenotify


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))


def item(name, title="T"):
    return news.parse(f"{name}.md", f"# {title}\n\nText.")


def test_every_file_is_short_enough_to_read():
    paths = [p for p in news.NEWS_DIR.glob("*.md") if p.name != "README.md"]
    assert paths
    for path in paths:
        found = news.parse(path.name, path.read_text())
        assert len(found.title) <= 60, f"{path.name}: the title is a heading, not a sentence"
        assert not found.title.endswith("."), path.name
        assert len(found.text.split()) <= 60, f"{path.name}: two or three short sentences"
    assert len(news.load()) == len(paths), "and the README is not news"


def test_a_file_is_read():
    found = news.parse("2026-12-16-wifi.md",
                       "# Hotel Wi-Fi\npr: 353\n\nOne line\nand its end.\n\nWhere: Protection\n")
    assert (found.id, found.title, found.pr) == ("2026-12-16-wifi", "Hotel Wi-Fi", 353)
    assert (found.text, found.where) == ("One line and its end.", "Protection")
    for name, source in (("wifi.md", "# T\n\nx"), ("2026-12-16-a.md", "T\n\nx"),
                         ("2026-12-16-a.md", "# T\n"), ("2026-13-40-a.md", "# T\n\nx")):
        with pytest.raises(ValueError):
            news.parse(name, source)


def test_new_is_what_was_not_looked_at():
    old, recent = item("2026-01-01-a"), item("2026-12-10-b")
    today = datetime.date(2026, 12, 15)
    assert news.unseen([recent, old], today) == [recent], "a first look has not missed a year"
    news.remember(news.SEEN, [recent])
    assert news.unseen([recent], today) == []
    # Merged later with an earlier date: still new to this person.
    assert news.unseen([recent, old], today) == [old]


def test_one_notice_after_an_update_and_none_on_a_new_computer():
    sent, opened, items = [], [], [item("2026-12-01-a", "A")]
    notice = updatenotify.NewsNotice(lambda *a: sent.append(a) or 7, lambda: opened.append(1),
                                     lambda: items)
    notice.check()
    assert sent == [], "nothing was updated yet"
    items[:0] = [item(f"2026-12-0{n}-x", f"N{n}") for n in (5, 4, 3)]
    notice.check()
    notice.check()
    assert [body for _s, body, _a in sent] == ["N5. N4. And 1 more."]
    notice.action(8, updatenotify.WHATS_NEW_ACTION)
    assert opened == []
    notice.action(7, updatenotify.WHATS_NEW_ACTION)
    notice.action(7, updatenotify.DEFAULT_ACTION)
    assert opened == [1, 1]


def test_a_notice_that_could_not_be_shown_is_tried_again():
    def broken(*_a):
        raise RuntimeError("no notifications yet")

    news.remember(news.TOLD, [])
    updatenotify.NewsNotice(broken, None, lambda: [item("2026-12-01-a")]).check()
    assert news.recall(news.TOLD) == set()
