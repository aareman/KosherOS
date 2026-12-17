# Architecture

POM OS is an immutable Fedora base, a GNOME desktop with three
per-account layouts, a content filter enforced per account at the network
layer, and administration without root. This page is the map; the pages
after it go into each part.

```mermaid
flowchart LR
    subgraph desktop [GNOME desktop]
        Admin[POM OS Admin]
        Store[POM OS Store]
        MyFilter[My Filter]
        Look[Look]
        Setup[First-boot wizard]
    end
    subgraph daemon [kosherd, the only privileged surface]
        DBus[D-Bus API, polkit gated]
        Policy[(policy.json)]
        Activity[(activity log)]
        Usage[(usage totals)]
    end
    subgraph enforcement [Enforcement, per account]
        NFT[nftables: per-user rules]
        DNS[dnsmasq: family DNS, ad blocking]
        Proxy[mitmproxy: pages, pictures, video]
        Search[SearXNG + POM OS front end]
        MCT[malcontent: which apps each account may run]
    end
    Admin -->|unlock once, then every call| DBus
    Store --> DBus
    MyFilter -->|read own settings| DBus
    Look -->|choose own desktop| DBus
    Setup --> DBus
    DBus --> Policy
    Policy -->|rendered on every change| NFT & DNS & Proxy & Search & MCT
    Proxy & Search -->|what they blocked| Activity
    Proxy & Search -->|counts and filter time| Usage
    Activity & Usage --> Admin
    Portal[Self-hosted portal, optional] -->|signed policy and lists| DBus
```

## Nobody has root

No `sudo` is shipped, the root account is locked, and a polkit rule removes
every polkit admin identity. That switches off every stock privileged
action: adding Flatpak remotes, rebasing the OS, changing the system
network. Stock update and package actions are denied quietly, with no
prompt, so desktop components do not pop a password dialog nothing could
satisfy.

The one privileged surface is **kosherd**, a root daemon with a D-Bus API.
For ordinary actions, the signed-in administrator can use the app directly.
Other accounts unlock it with an administrator's password through polkit.
The daemon keeps this unlock on the calling D-Bus connection.

**Protected changes** also require a fresh system prompt for each operation,
even for a signed-in administrator with POM OS Admin open. Check the operation
and cancel unexpected prompts. This applies to Admin, `kosherctl` and direct
D-Bus calls. Without a suitable polkit agent the change is refused. Root
retains its existing system maintenance exemption from polkit. Guardian
requirements still apply to root.

A short list of everyday settings is granted back to administrators without
a prompt, time zone, language, device name, joining a Wi-Fi network,
printers, colour profiles, so GNOME Settings works for a parent without
ever reaching services, packages or the image.

The daemon leans on the services that already exist, accountsservice,
Flatpak, bootc and NetworkManager, rather than reimplementing them.

**The guardian.** Optionally, every call that weakens the filter or could get
round it needs a second person's approval: creating, adopting or removing an
account and resetting its password; changing an account's mode, its sites, rules, categories, pictures, language, YouTube,
time limits or ports beyond the web; putting an account in a group or
changing the group; editing a list; approving a request; opening the store
or changing app blocks; approving an app; Wi-Fi sign-in; the guest account; ad blocking; the update channel;
going back to the previous version; enrolling in or leaving a portal; making someone an administrator; and
changing the guardian or turning it off.

There are two kinds, set in the setup wizard, under Protection and then
Guardian in POM OS Admin, or with `kosherctl guardian`:

- **A guardian password** belongs to no account, for a guardian who does not
  use the computer. Every administrator needs it. It is stored as a yescrypt
  hash.
- **A guardian account** is another administrator, who approves with their own
  login password. kosherd checks it against `/etc/shadow`, so there is no
  second copy. One-way, the guardian approves one administrator's changes and
  makes their own alone. Two-way, two administrators approve each other's.

With a guardian account, a caller who is not one of the two needs every
guardian's approval. That includes another administrator, root, and a family
member's account where POM OS Admin was unlocked with an administrator's
password, because polkit does not say whose password was typed.

Guardian approval covers the same connection for fifteen minutes after
the last protected change. Closing that connection ends its approval.
A new `kosherctl` process cannot borrow approval from Admin or a previous
command. Enter the Guardian password at the terminal prompt. Passing it in
a command argument is disabled for changes after setup. This separates
clients but cannot establish who typed a command or isolate an agent that
already has root access.
Changing the guardian itself always takes an approval of its own. Five wrong
passwords lock that guardian out for fifteen minutes. Setting up a guardian
account takes the login password of the other administrator as their
agreement. While the arrangement stands, neither account can be removed or
stop being an administrator.

A guardian who forgets their password cannot approve anything, and nobody
else on the computer can reset it.

The boot menu password is a way round the guardian. The wizard uses the
guardian's password for it unless another is typed. When a guardian is added
later, the guardian should choose a new one.

## Two planes of enforcement

**DNS.** systemd-resolved is masked. dnsmasq is the only resolver, on
loopback, with its upstream fixed to a family-filtered service. nftables
redirects every human account's port-53 traffic to it, so picking another
resolver is impossible. Everyone gets family-filtered DNS and ad blocking
as a baseline; per-account differences happen at the packet layer. There
are three resolver instances. The family one answers filtered and
whitelist accounts, the proxy and the system. Basic protection
(`dnsfilter`) accounts get one of their own that adds the categories they
block; the proxy also checks the requested hostname. Unfiltered accounts get
a plain one. The ad list is rendered into all three. A category a filtered
account blocks is never blocked in DNS: the proxy needs the site's real
address to show the page that says why.

**Packets.** One nftables table, rendered from the policy and loaded
fail-closed before the network comes up. Every packet is dispatched by the
owning uid:

| Mode | In the admin app | Enforcement |
|---|---|---|
| `none` | No internet | loopback and LAN printing only; everything else refused |
| `whitelist` | Approved sites only | HTTP Host and TLS SNI must be on this account's approved list; shared IP addresses grant no additional sites |
| `dnsfilter` | Basic protection | category checks at DNS and on HTTP Host/TLS SNI; HTTPS stays encrypted; named mail ports retain DNS-derived address limits |
| `filtered` | Filtered internet | every TCP connection diverted into the account's own proxy listener |
| `unfiltered` | No filtering | open |

An account with no policy falls through to `none`. A shared chain refuses
DNS over TLS, QUIC and a set of DNS-over-HTTPS resolver addresses,
including the unfiltered public resolvers. The browsers are also told to
leave DNS over HTTPS off: Firefox by its policy file, and Chromium, Chrome,
Edge and Brave by a managed policy in the place each one's Flatpak reads.
The same browser policies disable Encrypted ClientHello, including its
GREASE offer, because these modes must see the requested hostname.
Rootless containers do not
escape any of this: a user's network namespace reaches the host through an
ordinary process owned by that user, so the uid rules still match.

Hotel and airport Wi-Fi answers every request with a sign-in page until
somebody signs in. When the network changes, kosherd checks whether the
internet answers (`wifiportal.py`). If it does not, kosherd asks the network's
own resolver for one fixed address and follows the answer to the sign-in page.
The names on that page are then looked up at the network's resolver, and the
proxy lets them be at a private address. Nothing else changes: each account's
filter still reads the page, categories blocked for everybody are refused, and
an account limited to approved sites has the page read in full under the
strictest settings, because the network chooses the page's name. The
exception ends when the internet answers, when the computer leaves the
network, or after twenty minutes in any hour.

An administrator can also open a captive-portal window for one account, for
a network where that does not work. It permits only HTTP and
HTTPS for at most ten minutes; DNS continues through the local resolver.
Connections admitted by that exception are marked so they cannot stay
open beyond its expiry. Other protocols keep the account's usual limits.

Basic protection and approved-sites mode reject TLS without an approved
hostname or with an encrypted ClientHello. Basic protection also permits
an explicitly listed private-address device without a hostname. They keep the origin's certificate and do
not decrypt HTTPS. This cannot inspect an encrypted HTTP Host that differs
from SNI (domain fronting), or the contents of an approved site's tunnel;
use Filtered internet when request/content inspection is required. The
proxy resolves the approved name itself and pins the checked address, so
supplying another destination or changing DNS to a private address does
not turn it into a LAN relay.

Changing an account's filtering mode, approved names, name-only category
permissions or LAN-device permissions closes existing proxy connections.
An encrypted passthrough stream cannot learn new rules from later HTTP
requests, so it must reconnect under the new policy. Picture, text and
ordinary filtered-page rule changes still reload without restarting the
proxy.

Account-initiated direct network connections are tied to the policy revision that admitted
them. Applying a policy closes their network access in both directions;
applications using direct mail, SSH or UDP may need to reconnect. Local
and proxied connections retain their separate permission checks. Deploy
this change by booting the updated image so all direct flows are tracked.

The supervised modes refuse private-network direct mail, high UDP and
extra-port traffic. Printing and mDNS, explicit SSH-machine permissions,
and the approved Syncthing service keep their own permissions. To allow a
printer or NAS through the web proxy, add its exact hostname or private
address under Home network websites. The account's ordinary site/category
rules still apply. A whitelist entry or URL allow/bypass rule alone never
grants a private upstream connection, so an approved Internet site cannot
rebind to the router. Loopback and local daemon endpoints remain refused
even with a device permission. Proxy listener ports are restricted to
their own account and root, so an account cannot borrow another policy.

## Filtered mode

At the DNS and packet layers a request is only ever "some host". The path
is encrypted, so `site.com/videos` cannot be told from `site.com/learn`.
Filtered mode terminates TLS locally so the full address and the page are
visible, and it is the only mode that can read a page, judge a picture, or
apply YouTube limits.

The daemon generates a certificate authority once, installs it in the
system trust store, and enables Firefox's enterprise-roots policy. The
cost, that this account's HTTPS is decrypted on this machine, is stated in
the admin app beside the mode. The proxy runs as its own unprivileged user,
one loopback listener per filtered account, and never reads the policy: the
daemon renders only what each account needs into a file the proxy can
read. [Content filtering](content-filtering.md) and [pictures and
video](media-filtering.md) describe what it does with what it sees.

## Apps

POM OS hosts no package repository. Upstream Flathub is the source, and
only the daemon installs: polkit denies the Flatpak system-helper actions
to every non-root subject, and malcontent blocks user-scope installs. The
POM OS Store is open to every account, supervised ones included, because
safety comes from the daemon's decision rather than from hiding the store.
The Store asks the daemon what this account may have, asks it to install,
and shows progress streamed back over D-Bus.

The Store, its install service and compatible desktop launchers share one
app rule. It controls Store installation and GNOME's app menus, not the
execution of every program on disk. Other launchers and directly started
programs still meet the account's network filter:

1. **Blocks first.** Single apps and kinds of app a parent has blocked
   apply whatever else says. The kinds are the Store's own shelves,
   Internet, Work, Learning, Games, Music, Pictures & video, Developer
   tools, Utilities, folded from Flathub's categories.
2. **An approval settles it.** The approved list is what an administrator
   has said yes to by name.
3. **Approved only, or the whole store.** Every account starts with the
   approved list. A parent can open an account, or a group, to the whole
   store, and then:
4. **The content ceiling.** Flathub rates every app, and the daemon
   refuses anything above a fixed ceiling: nudity, sexual themes, bad
   language, gambling, drugs and graphic violence at none; cartoon and
   fantasy violence up to moderate; alcohol, tobacco and realistic
   violence up to mild. A short list of filter-circumvention tools, Tor
   launchers and VPN clients, is refused the same way. An app the index
   does not know is refused too, so being offline fails closed.

For a non-administrator with an app list or app blocks, GNOME's command
prompt and user-switch control are disabled, and the system terminal
launchers are hidden. Developer tools exempts the account from those
desktop restrictions. Root writes a dconf database and locks per account;
the session selects its profile at sign-in, so the first application of
these restrictions needs a new sign-in. These are desktop controls, not an
execution sandbox; the advanced desktop is not GNOME and does not enforce
its lockdown keys.

The app index is parsed once per catalogue download on a worker thread and
cached, so neither the Store nor a policy change waits on a forty-megabyte
parse. `kosherctl apps` shows and sets an account's access and blocks;
`kosherctl store` lists what is installed, what has an update, and updates
it, for a shell, a VM suite or a support call. For a person at a
terminal there is `kosher`, in the words apt and dnf taught: `kosher
install claude-code`, `kosher search`, `kosher list`, `kosher update`,
`kosher upgrade`, `kosher remove`, `kosher info`. It talks to the same
daemon under the same rules and shows the install as it happens. A
nixpkgs app the Store installed is checked against the channel the way
a Flatpak is checked against Flathub; `kosher update --local` and
`kosher upgrade --local` take in the rest of a developer's own nix
profile as well, run as them in their own shell, since those packages
are theirs and not the Store's.

A second source sits beside Flathub for what has no Flatpak, the AI coding
tools and a few editors and toolchains: upstream nixpkgs. A catalog entry
whose ref is `nixpkgs#<package>` is installed by the daemon into the asking
account's own Nix profile, as that account. The same rule decides it, and
because the profile is that account's alone there is no second gate to run
it. Each card in the Store says which source it is from. The Nix daemon
refuses an account on "No internet" outright, a build's downloads get the
strictest filter among the accounts with developer tools on (and only the
known source hosts nixpkgs fetches from, plus any an administrator added,
when one of those accounts is on approved sites only), and a terminal tool installed this way gets a launcher in the app grid that
opens a terminal running it.

The Nix daemon has a read-only system and home view, a private temporary
directory and a bounded capability set. It retains the mount and user
switching capabilities its own build sandbox needs. Builds fail if that
sandbox cannot start; they never silently fall back to an unsandboxed
build. `/nix` is mounted with `nosuid,nodev`. The early store-copy service
has separate filesystem, network and capability limits; it permits the
SELinux transition `restorecon` needs to label the copied store.

Finding a YouTube channel to approve runs in a short-lived sandbox as
`kosher-ytsearch`. The firewall lets that identity use the family resolver
and its dedicated proxy listener only. The proxy admits a POST to the
YouTube channel-search endpoint and refuses everything else. The helper
has no capabilities, cannot write the system or read homes, and has time,
memory and output limits. Root receives only the bounded channel list.

A Nix app that draws with OpenGL or Vulkan brings its own graphics loader,
which looks for the drivers in `/run/opengl-driver`, as on NixOS. POM OS
puts Mesa there: `kosher-nix-opengl.service` fetches a pinned Mesa from
NixOS's binary cache once, and a link in `/run` points at it. The pin is a
NixOS stable release, because a driver loads into the app's own process
and must not need a newer C library than the app has. The Store's apps
come from nixpkgs-unstable, which is always newer. Without this, Alacritty,
Ghostty, Cool Retro Term and kitty from nixpkgs cannot open a window, even
on a machine whose own drivers work. NVIDIA's proprietary driver is not
covered; POM OS does not ship it. `scripts/nix-opengl-pin.sh` moves the
pin to a new NixOS release.

A third source is the developer's own signed build, for an app whose Nix
build cannot run here. A Nix build brings its own OpenGL library, which
finds no graphics driver on Fedora, so kitty from nixpkgs refuses to open
even when the drivers are fine. A catalog entry whose ref is
`upstream#kitty` is fetched from kitty's own releases as the asking
account, checked against the developer's signing key that the image
carries, and unpacked into that account's home with a launcher and its
commands in `~/.local/bin`. A download whose signature does not check out
is thrown away, and the copy already there stays. Installing it also
removes the account's old kitty from nixpkgs.

Hex, Anomaly's voice dictation, comes the same way (`upstream#hex`), but
Anomaly ships one executable rather than a tarball. The Store reads Hex's
release manifest from anoma.ly, checks the download's size and SHA-256 and
Anomaly's ed25519 signature over that SHA-256, and only then lays it out
in the account's home exactly as Anomaly's own installer does: the program
under `~/.local/share/hex/versions/`, `~/.local/bin/hex`, a launcher, an
autostart entry and a user service. Hex reads that layout to update itself
from the same signed releases, so the Store reports whichever version Hex
last moved to. Removing it takes the program and launchers and keeps the
person's settings and downloaded speech models, as Anomaly's uninstaller
does. On GNOME, Hex takes its hold-to-talk key through the Global Shortcuts
portal and types through the Remote Desktop portal, so the person grants
both once in GNOME's own dialogs. On the other desktops it types with
`wtype`, which the image carries.

## The policy

One JSON document holds every account's settings and is the contract
between the daemon, the admin app and the portal. Its schema is in the
repository. A revision number and a source field are what make a second
writer safe.

## The portal

The portal is self-hostable and optional. It is a second writer of the
policy, so the device has to tell a genuine document from anything else,
and it does that with signatures rather than trust in the connection. The
portal generates an Ed25519 key on first start and signs every document; a
device pins the public half when it enrols with a one-time code, and
accepts a document only if the signature matches and the revision is
higher than the one it already applied, which is what stops an old,
looser policy being replayed at it. The device never signs and never holds
a private key, so a stolen device cannot forge policy for another one.

Sync is outbound only, every fifteen minutes, so no family machine opens
an inbound port. Enrolling and unenrolling take the guardian's approval.
Losing the portal does not unlock a device: the last applied policy keeps
being enforced.

## Tailscale

Tailscale is in the image, from Tailscale's own signed repository, but
`tailscaled` does not run until an administrator turns Tailscale on in
**Admin → Advanced**. kosherd then starts the service and keeps it
starting at boot; turning it off stops it and leaves the sign-in in place,
so turning it on again reconnects. A computer that was already signed in
before this switch existed keeps Tailscale on.

Once it is on, the administrator signs the computer in on the same page.
The daemon starts the sign-in and the page shows the address to open, on
this computer or a phone. Signing in takes the guardian's approval, because it puts the
computer on a network with other machines that every account can then
reach. Signing out does not. `kosherctl advanced tailscale on|off` and
`kosherctl tailscale` do the same from a terminal.

No operator is set on `tailscaled`, so an account can read its status but
only root can change it, and root is kosherd. Every sign-in runs
`tailscale up` with the whole configuration and `--reset`, so nothing set
another way survives it:

| Flag | Why |
|---|---|
| `--accept-dns=false` | tailscaled never rewrites `/etc/resolv.conf`; dnsmasq stays the only resolver |
| `--shields-up` | no tailnet machine can open a connection to this one |
| `--ssh=false` | Tailscale's own SSH server stays off |
| `--netfilter-mode=off` | tailscaled adds no firewall rules of its own; its usual ones accept anything arriving on `tailscale0` |
| `--accept-routes=false` | other machines' subnets are not routed through here |

Serve and Funnel are never used, and the input chain drops what nobody
asked for, on `tailscale0` as anywhere else.

**Names.** dnsmasq forwards the signed-in tailnet's own domain, for
example `tail230de1.ts.net`, to tailscaled's resolver at 100.100.100.100,
in both the family resolver and the plain one. So `git.tail230de1.ts.net`
resolves for every account and every other name goes where it always did.
Only that one tailnet is forwarded, not all of `ts.net`: tailscaled hands
a name it does not own back to the system resolver, and that would be a
loop. The forward is written when the daemon sees the computer signed in
and removed when it signs out.

**Tailscale's sites and the tailnet's names.** While the computer is
signed in, or a sign-in has started and is waiting, every account with
the internet may
reach `tailscale.com` and the hosts under it (the sign-in page and admin
console at `login.tailscale.com`, the downloads at `pkgs.tailscale.com`)
and the names of the one tailnet it is signed in to (`*.tail230de1.ts.net`
in the example). `tailscale.com` is in the category list of proxies and
VPNs, which supervised accounts block by default, and without this the
tailnet's names would be reachable from an approved-sites account only
if an administrator listed each one. The names join the system list, so
approved-sites and basic-protection accounts reach them, and the proxy
does not block them by category for a filtered account. That is all
"allowed" means: the proxy still reads and scores those pages and their
pictures like any other, and a block rule an administrator wrote still
wins. When the computer signs out, the names are taken away
again and the firewall's address sets are emptied. The daemon checks
after a sign-in, after a sign-out, whenever the admin app reads the
status, and shortly after it starts.

**Filtering.** tailscaled runs as root, so its own traffic is let out like
every system service's. An account's traffic is matched by its owner in
the output hook, before it is routed, so a tailnet address is one more
destination behind the same rules. That would hold for an exit node too,
but none is set: the admin app does not offer one and every sign-in
clears it. A filtered account reaches it through its proxy listener, a
basic-protection account on the web and mail ports, an approved-sites
account only by an approved name, and an account with no internet not at
all.

## First boot

The installer creates no users and asks no passwords. On first boot a
kiosk session runs the setup wizard instead of the login screen, so the
machine cannot be used before it is configured. The wizard sets the time
zone, creates the administrator, optionally sets up a guardian and
a boot-menu password, and shows the firmware checklist POM OS cannot enforce itself:
a firmware password, USB and network boot off, Secure Boot kept on.
Finishing writes a stamp, disables the unit and starts the login screen.

The installer does not ask for a time zone, so the wizard does. It shows
the zone Fedora's location service (the one Anaconda uses) gives for the
machine's internet address, or the installer's default when there is no
answer, and Continue keeps it; a search finds any other city. Screen-time
schedules and the daily usage count follow local time. The wizard runs as root, which may set
the zone through timedated without asking polkit, and it turns network
time on at the same time. The text setup asks the same question, with
Enter keeping the guess.

The setup interface is the one path that runs without an authorised
administrator, because none exists yet, and it is bounded: creating the
first administrator is refused once any administrator is in the policy,
and every setup method is refused once the stamp exists. A wizard
interrupted after creating the administrator can still resume, because
completion is the stamp, not the existence of an administrator.

## Device security

Settings, Privacy & Security, Device Security reports the firmware's
security checks. Three of them are the operating system's to answer, and
the image sets all three on the kernel command line:

| Kernel argument | What it answers |
|---|---|
| `lockdown=integrity` | the kernel refuses the paths that would let root rewrite the running kernel. Secure Boot turns this on by itself; saying it explicitly gives a machine booted without Secure Boot the same floor |
| `intel_iommu=on` | devices sit behind the IOMMU. Modern kernels do this where the firmware allows; older Intel parts need asking, and it costs nothing where it is already on |
| `mem_sleep_default=s2idle` | suspend to idle rather than deep sleep, which leaves the memory image where firmware attacks can reach it |
| `rd.shell=0` | a failed early boot never offers a dracut shell — a root prompt before the filter is up, on a computer where nobody should have root |
| `rd.emergency=reboot` | and instead of waiting at that prompt, the computer restarts |

The boot menu itself has a password: the first-boot wizard sets one by
default, the administrator's own unless another is typed, and the text
setup does the same. Starting the computer never asks for it; editing an
entry or opening GRUB's command line does. A machine installed before this
was the default sets one from **Admin → Protection → Boot menu password**.

Text consoles are for administrators. Ctrl+Alt+F3 and a serial line still
show a login prompt, but only an account in POM OS Admin's administrators
gets a shell there; anyone else is refused, so nobody steps outside the
desktop's app list, lock screen and time warnings. An administrator can
still sign in on one when the desktop will not start.

Nothing in the image loads an out-of-tree kernel module, so lockdown costs
the family nothing.

The rest of that panel is not the operating system's. Secure Boot, the
TPM, VT-d and the firmware revision are the owner's settings, in the
machine's firmware setup. Intel BootGuard, SPI flash write protection, the
management engine's manufacturing mode, pre-boot DMA protection and the
CPU's own protections are the vendor's, fixed when the machine was built.
On ordinary consumer hardware the panel will keep saying "checks failed"
however well the OS behaves, and one item stays red by design, because
Fedora swaps to zram and the check counts that as unencrypted swap.

So the panel is worth reading for the firmware settings a person can
change, and is not a verdict on the filter. Nothing on that screen affects
whether POM OS is filtering.

## Updates

The OS is a container image built on Fedora bootc. CI builds it, signs it
and publishes it. The machine downloads a new version in the background
on the schedule set on the Updates page in POM OS Admin (weekly unless
changed), or when a parent downloads it there, and starts it at the next
restart, keeping the previous version to go back to. It never restarts on
its own.
[Updates and channels](deployment.md) has the detail.


### Encrypted disks and optional TPM unlock

Encryption is a choice in the installer: off by default, and recommended
beside the box. An encrypted installation uses LUKS2 for the system data. The
administrator chooses the installer passphrase and verifies a separate
recovery key during setup. Neither credential is removed when TPM unlock
is enabled. The EFI and boot partitions remain readable so firmware can
start the system; TPM sealing detects changes to the measured boot path.

Optional automatic unlock requires UEFI Secure Boot in user mode and a
TPM2 SHA256 event log that matches PCRs 4, 7, 8 and 9. Enrollment checks the
measured kernel command line against `/proc/cmdline`, requires kernel and
initramfs measurements, and replays the event log against the TPM's current
PCRs. `systemd-cryptenroll` explicitly seals to those PCRs, with automatic
public-key/PCR-lock discovery disabled. PCR 7 alone is insufficient: a
signed alternate kernel or a modified initramfs must not receive the key.

Setup changes GRUB's password file, so enrollment waits until the next
manually unlocked boot. A root-only credential under `/var/lib/kosher/tpm`
inside the encrypted disk survives this single restart; successful token
verification deletes it. It is never copied into `/boot` or the initramfs,
or passed in arguments, the environment or logs. Canceling the setup choice
removes the pending credential. A failed enrollment keeps password and
recovery unlock available and retries on a later boot.

Enrollment is deliberately tied to one measured boot, rather than
silently trusting updates. OS/firmware changes can require manual unlock
and explicit administrator/guardian re-enrollment. A successful replacement
removes only the old slot created and recorded by POM OS whose salted metadata still
matches; other enrollments and recovery/password slots are retained.
This protects offline data; it does not defend against an already authorized
root process or an attacker with a saved recovery credential.
