"""What's new: what recent updates brought, newest first.

Read from the files in the image (kosherd/news.py), so it needs no internet.
Opening the page counts as reading it: the count in the sidebar clears, and
the items that were new stay marked until the page is left.
"""

from __future__ import annotations

import datetime

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from kosherd import news  # noqa: E402

from .common import tag  # noqa: E402
from .computer import _Page  # noqa: E402


def month(date: str) -> str:
    return datetime.date.fromisoformat(date).strftime("%B %Y")


class NewsRow(Gtk.ListBoxRow):
    def __init__(self, item: news.Item, is_new: bool):
        super().__init__(activatable=False, selectable=False)
        self.is_new = is_new
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=14,
                      margin_bottom=14, margin_start=14, margin_end=14)
        top = Gtk.Box(spacing=10)
        title = Gtk.Label(label=item.title, xalign=0, hexpand=True, wrap=True)
        title.add_css_class("heading")
        top.append(title)
        if is_new:
            mark = tag("New", "acc")
            mark.set_valign(Gtk.Align.CENTER)
            top.append(mark)
        box.append(top)
        box.append(Gtk.Label(label=item.text, xalign=0, wrap=True))
        if item.where:
            where = Gtk.Label(label=f"Find it in: {item.where}", xalign=0, wrap=True)
            where.add_css_class("dim-label")
            where.add_css_class("caption")
            box.append(where)
        self.set_child(box)


class WhatsNewPage(_Page):
    def __init__(self, win):
        super().__init__(win, "What's new", "news")
        items = news.load()
        unread = {item.id for item in news.unseen(items)}
        self.rows: list[NewsRow] = []
        groups: dict[str, Gtk.ListBox] = {}
        for item in items:
            name = month(item.date)
            if name not in groups:
                group = Adw.PreferencesGroup(title=name)
                groups[name] = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
                groups[name].add_css_class("boxed-list")
                group.add(groups[name])
                self.prefs.add(group)
            row = NewsRow(item, item.id in unread)
            self.rows.append(row)
            groups[name].append(row)
        if not items:
            self.prefs.add(Adw.PreferencesGroup(title="Nothing new yet"))
        news.remember(news.SEEN, items)
        sidebar = getattr(win, "sidebar", None)
        if sidebar is not None:
            sidebar.say_news()
