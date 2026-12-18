# How to contribute

POM OS is built by a small number of people for families who will never
read this page. That sets the bar for every change: a parent installs the
system, puts each person in a group, and is done. Nothing you add should
require them to understand it.

## What is welcome

You do not need to ask before sending any of these:

- **A site or a word the shipped lists miss**, or one they catch that they
  should not. The lists are meant to be complete out of the box, so every
  gap you close is closed for every family.
- **A sentence a parent would not understand**, anywhere in the apps, the
  block page or the setup wizard.
- **A claim in these docs that a booted machine proved wrong.** Most of
  this project has been tested far more than it has been lived with, and
  the docs say "built and tested" rather than "proven in a home" for that
  reason.
- **A bug report** with the version it happened on. See
  [reporting a problem](#reporting-a-problem) for what to include.

Larger changes, and anything that touches how the filter decides, are
worth an issue first so the approach can be agreed before the work is
done.

## Every change starts from an issue

The [open issues](https://github.com/aareman/pom-os/issues) are the plan
of record. If there is no issue for what you want to do, open one. Issues
and pull requests on the way to the first full release sit on the
milestone *The Road to v1.0.0*, so a change that is not on the milestone is
invisible to anyone looking at what is left.

A pull request links its issue with a `Closes #N` line in the description.

## Setting up

All tooling comes from [devenv](https://devenv.sh). Nothing is installed on
the host.

```sh
git clone git@github.com:aareman/pom-os.git
cd pom-os
devenv shell      # or let direnv do it when you cd in
just test         # unit suites without root or a VM
```

Entering the shell installs the git hooks. They check for merge-conflict
markers, stray large files, Python syntax, YAML syntax and shellcheck
findings, on commit and on push. None of them rewrites a file and they take
milliseconds. `just check` runs the same checks over every file rather than
only the staged ones.

If you work in git worktrees, the hooks still work: git keeps one hooks
directory for a repository and all of its worktrees, so the installed hook
is a dispatcher that asks git which tree is being committed to and runs
that tree's configuration. `just hooks` installs it into a checkout whose
shell has not been entered. Do not replace it with a hook that names a
path.

The picture models are opt-in because their runtime compiles for a long
time on first use. `KOSHER_DEV_MODELS=1 devenv shell` brings them in, and
`just fetch-models` downloads the model files.

## Finding your way around

| Path | What lives there |
|---|---|
| `services/kosherd/` | the privileged daemon, the policy engine, the filtering modules, the activity log and the `kosherctl` command line (Python) |
| `apps/admin/` | POM OS Admin, the parent's app (GTK4, libadwaita) |
| `apps/store/` | POM OS Store, open to every account |
| `apps/myfilter/` | My Filter, a read-only view of your own rules |
| `apps/welcome/` | the welcome an account sees at its first sign-in, admin or managed |
| `apps/look/` | Look, where each person picks their desktop |
| `apps/setup/` | the first-boot wizard |
| `services/search/` | the filtered search front end in front of SearXNG |
| `services/mitm/` | the mitmproxy addon that filters pages, pictures and video |
| `projects/portal/` | the self-hostable portal: signed policy and list updates (FastAPI) |
| `policy/` | the policy JSON schema and example policies |
| `os-image/` | the Containerfile and every file the image carries, including the word lists under `os-image/lists/` |
| `branding/` | the logo and wallpaper artwork, and the script that makes every raster from them |
| `scripts/` | list fetching, the live checks, the VM test suites, the release tooling |
| `docs/` | this site |
| `legacy/` | a retired prototype, kept for reference and not maintained |

The [architecture](architecture.md) page explains how the pieces fit, and
[testing](testing.md) explains what each test layer proves.

## The loops

Most work needs no image at all. The daemons and apps are ordinary Python
projects, and the decisions that matter are pure functions with tests.

```sh
just test                       # every unit suite
just test-app admin -k language # one group of widget tests
python3 -m pytest services/kosherd/tests/test_nft.py
just render                     # render the example policy and check it with nft
just admin-demo                 # the admin app on a pretend daemon with a sample family
just store-demo                 # the same for the Store
just docs serve                 # this site, with live reload
```

For anything that touches a running service, there is a machine that
stays up — master's image, installed and set up, the base `just pr-test`
keeps — and a change is on it seconds after it is saved:

```sh
just dev-vm                 # boot it (a window, a root shell on 127.0.0.1:2223)
just deploy                 # this checkout's code into it, services restarted
just test-vm kosher-dev 20  # a suite, inside it
just dev-vm ssh             # a shell in it
just dev-vm fresh           # start over from the base
```

The one change a deploy cannot carry is one to the Containerfile itself:
`just build && just vm-upgrade` updates the machine to the built image.
The older road, a stock Fedora cloud VM with the stack installed into it,
is still there: `just fedora-vm && just dev-install`, then
`just deploy-kosherd` and `just test-vm`.

Changes to the image itself go through a build:

```sh
just build        # build the OS image (layer-cached; minutes the first time)
just vm-rootless  # make a bootable disk from it, as your own user
just try          # boot a throwaway copy; the first boot runs the setup wizard
just vm-upgrade   # update a running VM to the image just built, without a new disk
just check-all    # the live checks inside the built image: firewall, resolver, redirect, services
just pr-test 168  # a whole pull request through a VM, start to finish
```

None of these needs sudo; being in the `kvm` group is enough. `just vm`
makes the same disk with bootc-image-builder, which runs as root. It and
`just iso`, which has no rootless equivalent yet, ask for the sudo
password first and keep it fresh until they finish, so the prompt never
appears in the middle of a long build.

## Making a change

**Add a test for what you changed**, and keep the decision separate from
the plumbing so the test can be a unit test. [Testing](testing.md#writing-a-new-test)
says where a new test belongs and why the security-critical parts are pure
functions.

**A failed operation undoes what it already did.** A daemon call that
fails part-way must leave the machine as it found it. The person on the
other end is a parent, not an operator who will clean up by hand.

**When the filter cannot do its job, it hides rather than shows, and it
says so.** A missing list, a model that timed out, a picture that could not
be read: the answer is to withhold the thing and report it on the
Protection page. A filter that has quietly stopped is worse than one that
never started.

**Lists are data, not code.** The word lists are one file per language
under `os-image/lists/`, and the three shipped files are built from them
with `just lists`. A test fails if the shipped files are stale. The README
in that directory says how to add a word or a language, and what to leave
out. Sites go in `scripts/curated-sites.json`.

**Write for the person who will read it.** Every string in the apps, the
block page, `kosherctl` output and these docs is read by someone who did
not write the code. Use ordinary complete sentences that say a concrete
thing and stop. Avoid slogans, paired fragments, invented metaphors and
warnings on every option. Read the finished screen back before you send
it.

**Discuss sensitive material with care.** Describe the category, the behavior
and the result without quoting restricted terms or passages. Use neutral
examples where they demonstrate the same problem. If a regression test needs
the original input, keep it in the fixture and refer to the test or file in
the discussion. Preserve accurate filter data and meaningful tests; keep
explanations appropriate without making them vague. This applies to issue
reports, reviews, commit messages, screenshots and user-facing text as well
as conversation with automated agents.

## Commits

Commit in small, focused steps as the work lands, rather than one commit at
the end.

The subject line uses a conventional prefix (`feat`, `fix`, `docs`, `test`,
`ci`, `build`, `chore`), optionally with a scope, followed by a sentence
that says what changed from the reader's side:

```
feat(admin): reset a supervised account's password
fix(youtube): the rules cover its API hosts, not only its site
docs: the readme says how the commit hooks work with worktrees
```

The subject does two jobs after the merge. It decides the version: a
`feat` moves the minor number and anything else moves the patch, and a
`!` after the type or a `BREAKING CHANGE` line in the body moves the minor
while the product is at 0.x. From 1.0, breaking changes require
[explicit major approval](deployment.md#versions) in Checks. The subject is
what the release notes are generated from, so write it for the person
running POM OS, not for whoever wrote the code.

## News

A change that people using POM OS should hear about gets a short file in
`services/kosherd/src/kosherd/data/news`, named `YYYY-MM-DD-what-it-is.md`:

```
# Sign in to hotel and airport Wi-Fi
pr: 353

When a network needs a sign-in page, POM OS opens it in a small window of
its own.

Where: Protection
```

The title is at most 60 characters, the text is two or three short sentences,
and "Where:" is optional. POM OS Admin shows these files under What's new,
and the weekly release on GitHub is written from them. Small fixes do not get
one: they are listed, folded away, from the pull request's "Release note"
section. A week without a news file gets no release.

## Pull requests

1. Branch from `master`.
2. Run `just test` before and after, and add the test for your change.
3. Open the pull request against `master`, linking the issue and on the
   milestone. A draft is fine while work continues.
4. In your first pull request, agree to the
   [contributor licence agreement](https://github.com/aareman/pom-os/blob/master/CLA.md) by adding the line it gives to
   the description. You keep the copyright in your work, and the agreement
   gives the project a licence to it that includes the right to change the
   project's licence later. [Licensing](licensing.md) says what the
   licence is and why the agreement is there.

On a pull request, CI runs the unit suites with coverage, byte-compiles
every app, and runs shellcheck over every script. It does not build the OS
image: that is built once, from the merge, so several open pull requests
do not each cost an eleven-minute build for an image nobody will run. A
change that should be seen on a real machine first gets the `try-image`
label, which builds the branch's image on every push and says in a comment
how to run it on a POM OS machine without losing the version it has;
[trying a pull request's build](deployment.md#trying-a-pull-requests-build)
explains what the machine does with it.

After a merge, CI gives the commit its version, publishes the image on the
`edge` channel, writes the release and rebuilds this site;
[updates and channels](deployment.md#versions) has the detail.

## Writing docs

The site is MkDocs with the Material theme. Pages are Markdown under
`docs/`, the navigation is in `mkdocs.yml`, and `just docs serve` previews
it at <http://127.0.0.1:8010/>. `devenv up -d docs` runs the same
preview behind the shell, and `devenv processes down` stops it. Blog posts
are files in `docs/blog/posts/`; one with `draft: true` in its front matter
shows in the preview and is left out of the published site. The Releases and Third-party pages are generated at build time; do not
edit them by hand.

The readme is for GitHub and the site is for everyone else, so they are
written separately. Document what the system does now. If the history of a
decision is the only way to understand it, give it one sentence.

## Reporting a problem

Say which build it happened on. The version is on the Updates page of
POM OS Admin, and in Settings under About.

Three commands on the machine help, and none needs root:

```sh
kosherctl status           # whether the filter is enforcing, and what is not loaded
kosherctl log -g youtube   # the filter services' recent journal, filtered by a pattern
kosherctl system health    # each failed system service, and the last lines it logged
```

There is no `sudo` and no root shell on an installed POM OS, so a report
will never be asked to run anything that needs one.


### TPM acceptance

`scripts/tpm-test.py` boots a new overlay with a software TPM and Secure Boot
firmware, creates a disposable LUKS container, and checks enrollment,
normal-restart unlocking, refusal after a changed boot measurement, and
both password and recovery fallback. The input disk is never written.
It needs `swtpm` from the dev shell and Microsoft-enrolled OVMF firmware.
Set `KOSHER_OVMF_CODE` and `KOSHER_OVMF_VARS` when those are not at the
Ubuntu `/usr/share/OVMF/OVMF_*_4M.ms.fd` paths.

```sh
python3 scripts/tpm-test.py --disk build/pr-test/RUN/machine.qcow2 \
  --key ~/.cache/kosher-pr-test/id_ed25519 --out build/tpm-acceptance
```

Use a new output directory for each run. This container-level test does
not replace a fresh encrypted-root installation, setup enrollment, and
password-free boot test on the built image.
