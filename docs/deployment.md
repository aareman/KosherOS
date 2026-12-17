# Updates and channels

POM OS is a container image. The machine downloads the newest version
of the image it follows, in the background on a schedule or when a parent
presses Check and Download on the Updates page in POM OS Admin, and
starts using it at the next restart, with the previous version kept to go
back to. It never restarts on its own. This page describes how a build gets
from a merge to a family's machine, what a machine does when an update goes
wrong, and what is still to be done before the first family installs it.

## Three things ship separately

| What | How it ships | Size |
|---|---|---|
| the OS | a container registry; downloaded in the background or from the admin app, used at the next restart | a few GB on first pull, small differences after |
| the category database | a signed manifest and a hash-verified download | about 190 MB, pulled on refresh |
| word lists, site rules, search terms | inside the signed portal bundle | kilobytes |
| the installer ISO | a file, for the first install only | GBs, pulled once |

Filter lists must never need an OS release, which is why the second and
third rows ship through the portal; [content
filtering](content-filtering.md#the-lists-shipped-updated-edited) describes
how the bundle and the database manifest are signed and checked.

## Versions

Checks calculates the next version from the highest reachable release tag.
A fix, documentation change or maintenance commit advances the patch.
A `feat:` or `feat(scope):` subject advances the minor and resets the patch.
For example, after `v1.4.2`, a fix gives `v1.4.3` and a feature gives `v1.5.0`.
When squashing a pull request, keep the prefix in the final commit subject.

A breaking change (`feat!:`, `fix(scope)!:` or a `BREAKING CHANGE:` footer)
advances the minor during 0.x. From 1.0 onward, it pauses publication until
a maintainer explicitly approves the next major. This applies even when
another commit in the batch adds a feature. Development builds remain available.

To approve a major, open **Actions → Checks → Run workflow** on `master`.
Enter the next major in **version**, for example `v1.0.0` or `v2.0.0`.
Leave **landed** off. Only the next major with minor and patch both zero is
accepted. The workflow builds and signs the image before reserving the tag.
The previous tag remains in place, even when it points to the same commit.
This makes a version available on Edge. Stable promotion is separate.

Routine merges need no input. The same calculated number goes into the
image and the Git tag. If another release takes that number during a build,
the job stops rather than tagging different bytes with the wrong version.
A documentation-only merge can receive a Git tag without a new image.
Each published Edge installer gets its own notes. Weekly releases summarize changes across builds.

The number reaches the OS, the installer's welcome screen, the ISO's file
name and the admin app's Updates page. A build made anywhere but CI calls
itself something like `0.7.0-dev.3+g2049571`, so it is never mistaken for a
release. `python3 scripts/version.py show` says what a checkout would be
called.

## Two channels

| Channel | Who | How it moves |
|---|---|---|
| `edge` | the maintainer's own machine, and testers | every merge to `master` that changes the image |
| `stable` | everyone else | a person promotes a version that has run well on edge |

`edge` is published by CI: every merge becomes `:edge`, alongside the
commit's own tag and the version's tag, signed twice with cosign: with the
POM OS key, which is the signature every machine checks, and keyless,
which records the build in the public transparency log. `stable` is
never built by a push. The "Publish installer or promote to stable" workflow, run by hand with a
version tag, verifies the signature on that version's image came from this
repository's CI, copies the same image to `:stable` and `:latest` without
rebuilding, and marks the release as the stable one. What families run is
a build somebody chose.

At the time of writing nothing has been promoted yet, so there is no stable
image; the first promotion makes one.

**A machine can move between channels.** The admin app's Updates page
shows the selected channel under **Update channel**. Choose **Stable** or
**Edge** from the dropdown and confirm with **Switch**. Cancel keeps the
previous choice. If a switch is pending, the picker shows the channel that
will take effect at the next restart. Switching downloads the other channel's current version straight away and
starts using it at the next restart, with accounts, settings and files
untouched. It takes the guardian password and is written to the activity
log, because putting the family computer on edge means builds nobody has
tried yet. `kosherctl system channel` does the same from the command line.
A switch stays inside the same image repository, so a fork or a locally
built image switches within itself and can never be pointed somewhere else.
A machine on no channel at all, a pinned version or anything installed
before channels existed, is shown as exactly that, with the note that it
will not update on its own.

**Updates download on their own.** Once a week by default, the computer
looks for a newer version on its channel, downloads it in the background
and leaves it for the next restart. The admin app's Updates page sets how
often under Automatic updates: daily, weekly, every 2 weeks, monthly, or
off, and `kosherctl updates auto` does the same. Off means no checks at all
until somebody presses Check. A timer runs once a day at a time picked for
each machine, catches up after the machine was off, and checks only when
the last check that worked is a full period old, so a check that failed
(no network, the registry down, a bad signature) is tried again the next
day and never reads as up to date. It waits on a metered network and on a
battery below 40%. The download is the same one the Download button
starts, signature checks included, and a failed one leaves nothing
staged. The version a machine went back from is not downloaded again
unless somebody asks for it. When an update is ready, everyone signed in
sees a small mark in the panel until the restart, and gets one notice
for that version, which `kosherctl updates notify off` or the switch on
the Updates page turns off. Restart on the mark asks for an
administrator's password on any other account.

**App updates have their own schedule.** Under Automatic updates on the Admin
Updates page, **App updates** offers Off, Daily, Weekly, Every 2 weeks and
Monthly. Choose **Install automatically** or **Notify; update manually**.
The app schedule starts off. It can match the system schedule or differ
from it, and either schedule can stay on while the other is off.

Scheduled app checks cover the computer's Flatpak apps and each managed
account's installed Nix apps, using the same update queue as the Store.
They wait on metered connections and batteries below 40%. Failed checks
or updates remain due for retry at the next daily run. Automatic installs
never restart the computer or close an open app. Open the app again to
use its new version.

In notification mode, each signed-in account receives a notice for new
available app builds, including only its own Nix apps. The session helper
checks for notices at sign-in and every 30 minutes; a build already
announced is not announced again. Install the updates from the Store's
Updates page. Off stops scheduled app checks and their notices; manual
checks and updates still work in the Store.

The terminal controls are independent too:

```sh
kosherctl updates auto monthly                 # system updates
kosherctl updates auto weekly --apps          # app updates
kosherctl updates mode update --apps          # install app updates automatically
kosherctl updates mode notify --apps          # announce app updates instead
kosherctl updates auto off --apps             # stop scheduled app checks
kosherctl updates --apps                      # settings and last run
```

## Installing

`just release-iso` pulls the stable image from the public registry and
builds an installer ISO from it, so the installed machine follows the
stable channel and updates itself. `just release-iso edge` does the same
for edge. The ISO is named after the version inside the image. A disk built
from a local image records that local name as its origin and never finds an
update, so an installer for a real machine is always built from the
registry.

The installer creates no users and asks no passwords; the first boot runs
the setup wizard instead, which also asks for the time zone. If the machine has exactly one internal drive
that is not the installer stick, the installer names that disk and shows
it as the destination — but writes no partitioning, because a complete
kickstart is one Anaconda installs without a click (#134): the person
confirms the disk, sees what will be erased, and presses Begin
Installation. With two or more candidate disks the installer asks, so a
second drive is never wiped unseen.

### Publishing the installer

After Checks signs a new Edge image and its version tag on `master`,
it runs **Publish installer or promote to stable** with the exact version.
The installer job checks the image digest and signature, builds the ISO,
then verifies the uploaded bytes through R2 and the public download domain.
It signs the checksums, publishes a GitHub testing prerelease such as
`edge-v0.33.0` with the changes since the previous Edge installer, and
updates [the Edge download page](https://downloads.pom-os.com/edge.html).
The [release history](releases.md) includes the versioned download and SHA-256.
A tag without a new image never starts an installer build.

If publication fails, check the installer job before retrying. An update can
already be available on installed machines while its ISO is still pending.
For a manual retry, run the installer workflow on `master`, select **edge**
and leave the checksum blank. Supply the current signed tag or leave it blank
to read the version from Edge. Run **Checks** with **Refresh the website**
selected to refresh the docs after a manual publication. Keep versioned Edge
objects while prerelease links are live and bypass caching for `edge.html`
and `edge.json`.

For Stable, select **stable** in the same workflow. Leave the version
blank for a storage test. It uploads 6 MiB of random data under `checks/`,
checks both R2 and the public URL, tests a range request, then deletes the
object. That run cannot promote a release. Enter a version tag alone to
stage an installer. This uploads a public file and attaches verification
assets to the release. The run summary gives its link, byte count and hash.
Download it, verify the signature and hash, then complete a real installation
on a spare machine. Record the test result and the version you tested.

Only after that succeeds, run the workflow again with the same version and
the tested ISO's SHA-256. This promotes the build to everyone on stable.
The job verifies the signed version and image digest, retrieves the exact
public ISO, and rejects any change to its bytes.

The `releases` GitHub environment admits only `master`. It supplies
`R2_ACCESS_KEY_ID` and `R2_SECRET_ACCESS_KEY` as secrets and `R2_BUCKET`,
`R2_ENDPOINT` and `R2_PUBLIC_URL` as variables. Scope the token to object
reads and writes on the release bucket. Keep the public domain connected
to R2. Builds run separately without bucket credentials.

Each run starts with the storage test. The builder checks the CI
signature, tags the selected digest locally as stable, and uses the interactive
installer configuration. The release job checks the SHA-256 of the transferred
ISO, uploads it under its version and hash, then reads it back from both R2
and the public host. Only verified downloads get a release link.
The release assets include a signed checksum and an installer manifest.
See [how to verify a download](install.md#verify-the-download).

After promotion, the URL field in
[`latest.json`](https://downloads.pom-os.com/latest.json) points to the
latest published installer. The manifest appears after the first successful
promotion. Bypass edge caching for both `latest.json` and `latest.html`. A failed final update can
leave this pointer one release behind. Re-run failed jobs with the original
artifact within one day. If that expires, reconcile existing assets before
rebuilding. Never replace a signed checksum to force a retry.

Keep all published versions while their release links are live. Retain no
test data. Configure a one-day lifecycle rule for `checks/` in case a job is
interrupted, and expire unfinished multipart uploads. Check the bucket's
storage and operation counts in Cloudflare after each release. Budget one
ISO per version plus upload parts and verification requests. Set billing
alerts and review [R2 rates](https://developers.cloudflare.com/r2/pricing/)
before enabling regular publication.

## Trying a pull request's build

Pull requests are not built into images on their own; the tests run, and
the image is built from the merge. For a change that should be seen on a
real machine before it merges, put the `try-image` label on the pull
request. CI builds the image from the branch, signs it with the POM OS
key, publishes it as `ghcr.io/aareman/kosher-linux:pr-<number>` and leaves
a comment on the pull request saying so. Every later push to the branch
builds it again while the label is there, replacing the earlier build.

On a POM OS machine, an admin with the update right runs it with the
guardian password:

```sh
kosherctl system try <number>
```

The version running now is kept. The first try pins that deployment, so it
stays on the disk however many builds are tried after it; the build then
downloads and is used from the next restart, exactly as an update is.
Trying the same number again after a new push fetches the new build, and
trying another number replaces the earlier test build. The disk holds the
kept version, the build being tried and, until the next try, the one tried
before it, so that going back from a build that does not boot lands on
something that did. `kosherctl system status` lists them, with the kept one
marked. On a test build, "update" fetches that pull request's newest build;
the channels page says the machine is on no channel, which is the truth.

```sh
kosherctl system try done
```

goes back to the kept version at the next restart, with no download, and
stops keeping it: updates then continue on its channel as before. A tag
works in place of a number (`kosherctl system try v0.14.0`), always within
the machine's own image repository. The admin app offers none of this; a
family computer has no reason to run a build nobody has tested.

## Going back

The daemon knows which image is booted and which one "go back" would return
to. The admin app's Updates page has a "Go back to the previous version"
control that names the version it would return to and is disabled with a
reason when there is nothing to go back to. `kosherctl system rollback`
does the same. Going back needs the update right and the guardian
password. The older version brings the filter it was built with, which
can be weaker than the one running now, so it is treated like any other
filter change. Both directions are written to the activity log.

**The machine puts itself back on its own.** greenboot runs a required
health check on every boot: the daemon is up, the resolver answers on
loopback, the firewall table is loaded, and, where somebody is in filtered
mode, the proxy is running. If a newly staged image fails that, the boot
counter runs down and the machine returns to the deployment it came from.
Every assertion in that check is local. It never tests whether the
internet works, because a family's router being off must not roll the
operating system back, and there is a test asserting the script reaches no
network.

This path has been verified against the units and tested as a script, and
has not yet been watched firing on a deliberately broken image. That needs
a VM boot.

## Settled decisions

**Distribution is public and the OS is free.** Anyone may download and
install POM OS. There is no per-device authentication on the registry
and no licence gate on the OS. Besides being the point of the project, it
keeps the free tier of a public registry available, which is the largest
hosting subsidy the project gets.

**No cost per device.** POM OS is free to install and free to keep
updated, and the filter lists refresh without an account. Any design that
puts a per-family cost in the update path, metered egress, hosting that
scales with installs, a subscription in the way of lists, contradicts
that.

**Hosting is GitHub-first.** ghcr.io for the image, GitHub Releases for the
ISO, GitHub Pages for this site, GitHub Actions for CI, and one small VPS
for the always-on portal. Not a hyperscaler: this
is an egress-dominated product and metered egress is the wrong bill.

**Bandwidth is dominated by image pulls**, so anything that reduces layer
churn per release is worth effort. The daemon and the apps are the last
layers in the Containerfile for this reason.

**The signing key does not live at any provider.** An offline copy exists
before a single machine is fielded. Losing it is the one unrecoverable
failure in this design.

**The machine verifies.** `/etc/containers/policy.json` on every machine
accepts an image from POM OS's own repository only with the POM OS
key's signature, refuses an unknown registry, and takes the public
registries a developer pulls from as they are, because rootless podman
reads the same policy. bootc checks that policy for a deployment marked
to enforce it; the installer leaves a machine unmarked, and the first
update kosherd runs marks it, so that update and every one after it is
verified. Keyless signatures are not what the machine checks: podman and
bootc can verify a keyless identity only by email, and a build's identity
is a workflow address.

## What is still to do

In the order it blocks a family installing POM OS.

1. **List updates without enrolment.** Today the only path to fresh lists
   is a family enrolling in a portal. A shipped product has to refresh the
   category database and word lists on every machine out of the box,
   because requiring a non-technical parent to enrol somewhere before
   their lists stop going stale is the same failure as requiring them to
   curate the lists. The plan is to split the portal into a public update
   service, an unauthenticated download of the signed bundle with the
   public key pinned into the image, and the per-family portal for
   enrolment and policy. Same code, two deployments.
2. **The list build belongs in CI, not the image build.** The image build
   fetches the category lists from UT1, or from their GitHub mirror when
   UT1 is down, and fails when a category a family can switch on comes
   out short, so a bad upstream day means no image that day rather than
   an image with empty lists. A nightly job should build the database,
   publish it as a release asset, and publish the signed manifest; the
   image then carries the last good snapshot and machines pull newer on
   their own.
3. **Downloads.** A download page with the ISO, its SHA-256, its signature
   and instructions for checking them.

## Costs

Near zero by construction, and it has to stay that way as adoption grows.
ghcr is free for public images with no meaningful egress cap, and bootc
pulls only changed layers. GitHub Pages and Releases are free.

The category database should be a GitHub Release asset rather than a file
on the VPS: its manifest is signed, so the download itself can come from
anywhere free and CDN-backed. That leaves the VPS serving only the signed
manifest and the policy endpoints, kilobytes per device per day, so the
recurring bill is one small VPS whether ten families or ten thousand are
running POM OS.
