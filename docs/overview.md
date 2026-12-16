# KosherOS

**A family computer that is filtered, locked down, and still a real computer.**

A Linux distribution for frum families: a modern GNOME desktop on an immutable Fedora
base, with a content filter that lives on the machine itself and a parent in charge
without anyone having root. Powered by Fedora.

!!! warning "Pre-alpha"

    Everything here is built and covered by tests, but very little has been lived with
    on a real machine yet. See [what is and is not proven](#status).

[Releases](releases.md){ .md-button } [What works](supported.md){ .md-button }
[How it is built](architecture.md){ .md-button }

![The admin app: a sidebar listing every person in the family and the administration
pages, with one person's page open](images/admin-person.png)

## The idea

KosherOS comes at filtering from a different direction: it builds the operating system
around what a Jewish family needs. The filter runs on the machine, works for every browser
and every app, cannot be uninstalled by the person it applies to, and is configured by a
parent in the family's own words: *hide immodest pictures*,
*replace bad language with a milder word*. It is also a kosher filter for Linux, which has
not had one, and which many developers use.

Three ideas hold it together.

**Complete out of the box.** A parent installs it, puts each person in a group of their own
naming, or leaves the strict default, and is done. The category lists, word lists and
picture filter ship whole; adding a site or a word is possible, but never required.

**Local first.** Filtering happens on the device, on modest hardware, with no account and
no subscription. Nothing about what the family reads leaves the house.

**Locked, not hidden.** There is no root. The root filesystem is read-only and updates are
atomic and signed. The one privileged surface is a small daemon, and the only thing it
will do for a parent is what the app offers. An optional *guardian*, a second person,
has to approve any change to accounts or filtering: with a password of their own, or as a
second administrator with their login password. Two administrators can guard each other.

## What a family gets

Groups the family names. Nothing ready-made ships: *Child* means something different in
every home. A parent tunes one account, saves it as a group, and puts the others in it; change
the group and every account in it changes. An account in no group gets the strict default,
and each kind of internet comes with complete settings of its own. The groups below are
examples of what a family might make (they are the sample family's), not something the system
decides for them.

| Group | Web | Pictures | Language | YouTube | Apps |
|---|---|---|---|---|---|
| **Default** (no group) | filtered: adult, gambling, dating, social, video and more blocked | immodest hidden | replaced | strict; entertainment, gaming, music and Shorts blocked | approved apps only |
| **Little ones** | only an approved list of sites | none from the web | replaced | none | approved apps only |
| **Kids** | filtered: adult, gambling, dating, social, video and more blocked | immodest hidden | replaced | strict; entertainment, gaming, music and Shorts blocked | approved apps only |
| **Teens** | filtered: adult and gambling blocked, news and approved video allowed | immodest hidden | replaced | moderate | the whole store, games blocked |
| **Grown-ups** | filtered: adult content and filter bypasses blocked | immodest hidden | left alone | moderate | the whole store |

**Filtering that reads the page, not just the address.** In the filtered modes the machine
inspects the connection locally, so it can block a *page* rather than a whole site, clean
up language on a page that is otherwise fine, judge a page nobody has catalogued by its
words, cover the figure in a picture instead of blanking the site, look inside a video a
few frames at a time, and apply YouTube limits inside the app rather than on top of it.
Ads and trackers are blocked at the resolver for every account, the way a Pi-hole does it.
See [content filtering](content-filtering.md) and [media filtering](media-filtering.md).

**Search that respects the filter.** A local SearXNG behind a KosherOS front end filters
results with the same policy as the traffic, so a filtered user never clicks into a block
page and a whitelist user can finally *see* what the whitelist contains. See
[search](search.md).

**Apps, as much of the store as each account should have.** The KosherOS Store installs
from upstream Flathub. An account starts with only the apps a parent has approved. A parent
can open an account, or a whole group, to the whole store and block kinds of app (games,
internet, music and so on) or single apps; the blocks apply to running as well as installing.
An account opened to the store never sees an app rated for nudity, sexual themes, bad
language, gambling, drugs or graphic violence, or a tool for getting around the filter, unless
a parent approves it by name. The Store keeps apps current: an Updates shelf is always there,
with a Check for updates button that asks Flathub, and nixpkgs for the account's own apps,
one button per app and one for all of them. Installed lists everything on the machine and Installing shows what is in hand. A guest
account can be switched on, given its own kind of internet, and is wiped at sign-out.

**A window for the person being filtered.** *My Filter* is a read-only app on every account
that says, in plain language, what applies to you. A child who can see the rules is likelier
to accept them than one who only ever meets a blocked page.

**Your own desktop.** *Look* is where each person picks their desktop, classic, tiling or
advanced, and tunes the classic taskbar. Which program draws the windows changes nothing
about the filter, so this needs no admin.

## What the parent sees

Signed in as an administrator, the admin app and the system settings never ask for a password; on any other account the admin app asks for an administrator's password once and keeps it for the sitting.

Everyone chooses their own password the first time they sign in, and changes it afterwards in
Settings under Users. A forgotten one is not the end of the account: a parent resets it from the
person's Account tab, and the login screen asks them for a new password at their next sign-in.
Nobody is ever handed a password somebody else has read, and an administrator's own password
can only be changed by that administrator.

<div class="grid cards" markdown>

- ![One person's page](images/admin-person.png)

    **One person, one page.** The filter mode as a badge, the protection as chips, how far
    the account has drifted from its group with a way back, what was blocked today with an
    Allow button beside it.

- ![The activity page](images/admin-activity.png)

    **The filter's own diary.** What it blocked, hid or refused, newest first, with the
    people as filters. A record of the filter, not of the person: what was allowed through
    is never written down.

</div>

![The Protection page: is the filter working, what applies to everyone, and who may change
it](images/admin-protection.png)

**Everyone is one click away.** The sidebar lists the family by name, with a badge when
somebody is waiting on an answer, and below them
*Administration*: the activity feed and what is not about one person, in three pages:
Protection, Apps and Updates. Protection opens on whether the filter is
actually working, and then on the things one machine can only answer once: ad and tracker
blocking, the word lists, the guardian. Updates shows the version the computer is
running, what an update would bring, the way back if one went wrong, and which of the two
channels it follows: Stable, which almost every family wants, or Edge, which gets
every new build the day it is made. Moving between them downloads the other version now and
starts using it at the next restart. Nothing on the computer is lost.

Requests come first: when somebody asks for a blocked page from the block page, a blue
banner under the page's header says so and one click answers it. Filter health is honest:
if picture checking has backed off or a service is down, Protection wears an amber count in
the sidebar and its page says exactly what is not being enforced.

## How it works

Nobody has root: no `sudo` is shipped, the root account is locked, and the one privileged
surface is a small daemon the apps talk to over D-Bus. The daemon turns the family's policy
into per-account firewall rules, resolver configuration, proxy filtering, search filtering
and app permissions, and everything the filter blocks goes into one activity log the admin
app reads. [Architecture](architecture.md) has the map.

## Getting started

Nothing is hosted for download yet. To try KosherOS on a spare computer once an installer
is published, follow [the installation guide](install.md). To build it yourself, or to open
the admin app and the Store against a sample family without installing anything, see
[how to contribute](contributing.md#the-loops).

## Status

Built and covered by tests: over twelve hundred unit tests, widget tests that build the
real GTK screens, and live checks that exercise the firewall, the resolver and the proxy
inside the built image.

Not yet proven: time on a booted machine. Several recent pieces have been seen rendering
but not used on a real KosherOS session, and the update-rollback path has never fired for
real. Treat every claim here as "built and tested", not "proven in a home".

What has to happen before the first family installs it is on the
[updates and channels](deployment.md) page, and every build so far is on the
[releases](releases.md) page.
