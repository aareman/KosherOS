"""The guardian in KosherOS Admin: asking for an approval, and choosing who
gives it (#80).

A computer has no guardian, a guardian password, or a guardian account:
another administrator who approves with their own login password. Who has to
approve, and whether they did, is kosherd's answer every time
(guardian_needed); nothing here remembers it.
"""

from __future__ import annotations

import os

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from .common import error_text, pointer_cursors, run_async, submit_on_enter  # noqa: E402


# -- in words ------------------------------------------------------------------------

def _names(policy: dict) -> dict[int, str]:
    return {u["uid"]: u["username"] for u in policy.get("users", [])}


def mode_of(policy: dict) -> str:
    guardian = policy.get("guardian", {})
    if not guardian.get("enabled"):
        return "none"
    return "account" if guardian.get("guards") else "password"


def summary(policy: dict) -> str:
    """The guardian as it is now, for the row on the Protection page."""
    mode = mode_of(policy)
    if mode == "none":
        return "None. Any administrator can change accounts and filtering."
    if mode == "password":
        return "Guardian password. Changes to accounts and filtering need it."
    names, guards = _names(policy), policy["guardian"]["guards"]
    guarded, guardian = (names.get(guards[0][k], "?") for k in ("guarded", "guardian"))
    if len(guards) == 2:
        return f"{guarded} and {guardian} approve each other's changes."
    return f"{guardian} approves {guarded}'s changes."


def held_by_guardian(policy: dict, uid: int) -> str:
    """Why this account cannot be removed or stop being an administrator,
    or "" when the guardian has nothing to do with it."""
    names = _names(policy)
    for g in policy.get("guardian", {}).get("guards", []):
        if uid == g["guardian"]:
            return (f"This account is {names.get(g['guarded'], '?')}'s guardian. To change "
                    "that, go to Protection and then Guardian.")
        if uid == g["guarded"]:
            return (f"{names.get(g['guardian'], '?')} is this account's guardian. To change "
                    "that, go to Protection and then Guardian.")
    return ""


# -- asking for an approval ------------------------------------------------------------

def ask_approval(win, approvers: list[dict], minutes: int, then, on_cancel=None,
                 error: str = "") -> Adw.AlertDialog:
    """Ask everyone in `approvers` for their password, and call `then` once
    kosherd has accepted them all. A wrong one is asked for again, with what
    was wrong, rather than closing the whole thing with a toast."""
    names = [a["username"] for a in approvers if a["username"]]
    if not names:
        heading = "Guardian password"
        body = f"This change needs the guardian. Other changes can follow for {minutes} minutes."
    else:
        heading = f"{' and '.join(names)} must approve this"
        body = ((f"{names[0]} types their login password here. " if len(names) == 1 else
                 "Each of them types their login password here. ")
                + f"Other changes can follow for {minutes} minutes.")
    dialog = Adw.AlertDialog(heading=heading, body=body)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    if error:
        label = Gtk.Label(label=error, wrap=True, xalign=0)
        label.add_css_class("error")
        box.append(label)
    entries = []
    for approver in approvers:
        if len(approvers) > 1:
            box.append(Gtk.Label(label=approver["username"], xalign=0))
        entry = Gtk.PasswordEntry(show_peek_icon=True, hexpand=True)
        entry.update_property([Gtk.AccessibleProperty.LABEL],
                              [f"{approver['username']}'s password" if approver["username"]
                               else "Guardian password"])
        entries.append(entry)
        box.append(entry)
    dialog.set_extra_child(box)
    dialog.add_response("cancel", "Cancel")
    dialog.add_response("ok", "Approve")
    dialog.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
    dialog.set_default_response("ok")
    dialog.set_close_response("cancel")
    # Enter goes to the next empty field, and from the last one approves.
    for entry, following in zip(entries, entries[1:]):
        entry.connect("activate", lambda _e, f=following: f.grab_focus())
    submit_on_enter(dialog, "ok", entries[-1])

    def check():
        left = list(zip(approvers, [e.get_text() for e in entries]))

        def verify():
            while left:
                approver, password = left[0]
                win.client.approve(approver["uid"], password)
                left.pop(0)

        run_async(verify, lambda _r: then(),
                  lambda e: ask_approval(win, [a for a, _p in left], minutes, then, on_cancel,
                                         error=error_text(e)))

    def on_response(_d, response):
        if response == "ok":
            check()
        elif on_cancel:
            on_cancel()

    dialog.connect("response", on_response)
    dialog.present(win)
    entries[0].grab_focus()
    return dialog


# -- choosing the guardian ----------------------------------------------------------------

class _Choice(Adw.ActionRow):
    """A row that is one of several answers."""

    def __init__(self, title: str, subtitle: str, first: "_Choice | None", on_change):
        super().__init__(title=title, subtitle=subtitle, subtitle_lines=4, use_markup=False)
        self.check = Gtk.CheckButton(valign=Gtk.Align.CENTER,
                                     group=first.check if first else None)
        self.add_prefix(self.check)
        self.set_activatable_widget(self.check)
        # Between two answers neither is active for a moment.
        self.check.connect("toggled", lambda c: c.get_active() and on_change())


class GuardianDialog(Adw.Dialog):
    """No guardian, a guardian password, or a guardian account."""

    def __init__(self, win):
        super().__init__(title="Guardian", content_width=560, content_height=700)
        self.win = win
        self.me = getattr(win.client, "uid", None) or os.getuid()
        self.mode = mode_of(win.policy)
        admins = [u for u in win.policy.get("users", []) if u.get("admin")]
        self.i_am_admin = any(u["uid"] == self.me for u in admins)
        self.others = [u for u in admins if u["uid"] != self.me]
        self._ready = False

        page = Adw.PreferencesPage()
        kind = Adw.PreferencesGroup(description=(
            "A guardian is a second person who approves changes to accounts and filtering, "
            "so that nobody can loosen their own filter alone."))
        self.kinds: dict[str, _Choice] = {}
        for key, title, text in (
                ("none", "No guardian", "Any administrator can change accounts and filtering."),
                ("password", "Guardian password",
                 "For a guardian who does not use this computer. Every administrator needs "
                 "this password to make a change."),
                ("account", "Guardian account",
                 "Another administrator approves changes by typing their own login password.")):
            row = _Choice(title, text, self.kinds.get("none"), self._refresh)
            self.kinds[key] = row
            kind.add(row)
        page.add(kind)

        self.password_group = Adw.PreferencesGroup(
            title="New guardian password" if self.mode == "password" else "Guardian password",
            description="The guardian types it. At least 6 characters.")
        self.new = Adw.PasswordEntryRow(title="Password")
        self.again = Adw.PasswordEntryRow(title="Confirm password")
        for row in (self.new, self.again):
            row.connect("changed", lambda _e: self._refresh())
            row.connect("entry-activated", lambda _e: self._save())
            self.password_group.add(row)
        page.add(self.password_group)

        self.account_group = Adw.PreferencesGroup(title="Guardian account")
        self._account_rows()
        page.add(self.account_group)

        self.boot_note = Adw.PreferencesGroup(
            title="The boot menu",
            description=("Anyone who knows the boot menu password can start the computer without "
                         "filtering. If a guarded administrator knows it, let the guardian choose "
                         "a new one under Boot menu password."))
        page.add(self.boot_note)

        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda _b: self.close())
        self.save = Gtk.Button(label="Save")
        self.save.add_css_class("suggested-action")
        self.save.connect("clicked", lambda _b: self._save())
        header.pack_start(cancel)
        header.pack_end(self.save)
        view = Adw.ToolbarView()
        view.add_top_bar(header)
        view.set_content(page)
        self.set_child(view)
        self.connect("map", lambda _d: pointer_cursors(self))

        self.kinds[self.mode].check.set_active(True)
        self._ready = True
        self._refresh()

    def _account_rows(self) -> None:
        self.other_row = self.consent = None
        self.ways: dict[str, _Choice] = {}
        if not self.i_am_admin or not self.others:
            if not self.i_am_admin:
                title, text = ("Sign in as an administrator",
                               "Open KosherOS Admin from your own administrator account to set "
                               "up a guardian account.")
            else:
                title, text = ("There is no other administrator yet",
                               "Add an account for the guardian and make it an administrator on "
                               "its Account tab. They sign in once to choose their password, and "
                               "then you can select them here.")
            row = Adw.ActionRow(title=title, subtitle=text, subtitle_lines=4)
            row.add_prefix(Gtk.Image(icon_name="dialog-information-symbolic"))
            self.account_group.add(row)
            return
        self.other_row = Adw.ComboRow(
            title="The other administrator",
            model=Gtk.StringList.new([u["username"] for u in self.others]))
        self.account_group.add(self.other_row)
        for key in ("two", "mine", "theirs"):
            row = _Choice("", "", self.ways.get("two"), self._refresh)
            self.ways[key] = row
            self.account_group.add(row)
        self.consent = Adw.PasswordEntryRow()
        self.consent.connect("changed", lambda _e: self._refresh())
        self.consent.connect("entry-activated", lambda _e: self._save())
        self.account_group.add(self.consent)

        guards = self.win.policy.get("guardian", {}).get("guards", [])
        mine = [g for g in guards if self.me in (g["guarded"], g["guardian"])]
        way = "two"
        if mine:
            other = next(u for g in mine for u in (g["guarded"], g["guardian"]) if u != self.me)
            for i, user in enumerate(self.others):
                if user["uid"] == other:
                    self.other_row.set_selected(i)
            if len(mine) == 1:
                way = "mine" if mine[0]["guarded"] == self.me else "theirs"
        self.ways[way].check.set_active(True)
        self.other_row.connect("notify::selected", lambda _c, _p: self._refresh())

    # -- state ---------------------------------------------------------------

    def chosen(self) -> str:
        return next(k for k, row in self.kinds.items() if row.check.get_active())

    def way(self) -> str:
        return next(k for k, row in self.ways.items() if row.check.get_active())

    def other(self) -> dict | None:
        return self.others[self.other_row.get_selected()] if self.other_row else None

    def _approves_me_now(self, other: dict) -> bool:
        """The other administrator is already asked as my guardian, so the
        same password is not asked for a second time as their agreement."""
        return any(g["guarded"] == self.me and g["guardian"] == other["uid"]
                   for g in self.win.policy.get("guardian", {}).get("guards", []))

    def _refresh(self) -> None:
        if not self._ready:
            return
        chosen, other = self.chosen(), self.other()
        self.password_group.set_visible(chosen == "password")
        self.account_group.set_visible(chosen == "account")
        self.boot_note.set_visible(chosen != "none")
        if other:
            name = other["username"]
            for key, title, text in (
                    ("two", "Two-way: you approve each other's changes",
                     f"You need {name}'s password to make a change, and {name} needs yours."),
                    ("mine", f"One-way: {name} approves your changes",
                     f"You need {name}'s password to make a change. {name} can make "
                     "changes alone."),
                    ("theirs", f"One-way: you approve {name}'s changes",
                     f"{name} needs your password to make a change. You can make changes "
                     "alone.")):
                self.ways[key].set_title(title)
                self.ways[key].set_subtitle(text)
            self.consent.set_title(f"{name}'s login password, to agree to this")
            self.consent.set_visible(not self._approves_me_now(other))
        if chosen == "none":
            ok = self.mode != "none"
        elif chosen == "password":
            ok = len(self.new.get_text()) >= 6 and self.new.get_text() == self.again.get_text()
        else:
            ok = other is not None and (self._approves_me_now(other)
                                        or bool(self.consent.get_text()))
        self.save.set_sensitive(ok)

    def _save(self) -> None:
        if not self.save.get_sensitive():
            return
        chosen, client = self.chosen(), self.win.client
        if chosen == "none":
            work, done = (lambda: client.disable_guardian()), "The guardian is off"
        elif chosen == "password":
            password = self.new.get_text()
            work, done = (lambda: client.set_guardian_password("", password)), \
                "Guardian password set"
        else:
            other, way = self.other(), self.way()
            guarded, guardian = (other["uid"], self.me) if way == "theirs" \
                else (self.me, other["uid"])
            agreed = {other["uid"]: self.consent.get_text()} if self.consent.get_text() else {}
            work, done = (lambda: client.set_guardian_accounts(
                guarded, guardian, way == "two", agreed)), "Guardian account set"

        def saved(_r):
            self.win.toast(done)
            self.win.reload()
            self.close()

        def go(_pw):
            run_async(work, saved, lambda e: self.win.toast(error_text(e)))

        # The guardian there is now approves being changed, every time.
        self.win.with_guardian(go, fresh=True)
