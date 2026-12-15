# What works on a filtered machine

KosherOS filters the whole computer, not one browser. This page says what
that covers. Where something is listed as supported, there is a test
behind it in the repository; where a limit is stated, it is a real one.

## Browsers and the web

| Software | On a filtered account | Notes |
|---|---|---|
| Firefox | supported | The filter's certificate is trusted through the enterprise-roots policy the image ships. |
| GNOME Web (Epiphany), Chromium and other browsers | supported | They read the system trust store, which holds the filter's certificate. |
| Any Flatpak app that fetches from the web | supported | The app must be approved in the KosherOS Store first. Inside a Flatpak, `/etc` belongs to the app's runtime, so KosherOS keeps a copy of the system's certificate list in `/var/lib/kosher-ca` and shares it with every Flatpak app through a system-wide override, with `SSL_CERT_FILE` and the other certificate variables pointing at it. A person's own `flatpak override` for an app still takes precedence. |
| Syncthing | with an administrator's permission | From the Store, once an administrator turns it on under Advanced. Files from paired devices are not filtered; see [content filtering](content-filtering.md#syncthing). |
| Sites behind a captive portal (hotel, airport Wi‑Fi) | supported | The sign‑in page opens in a window of its own, for any account, and goes through that account's filter. It closes once the internet works. If a network's page does not open this way, an administrator can use "Allow Wi‑Fi sign‑in" on the person's page, which lets that account past the filter for ten minutes. |
| Certificate pinning inside an app | not filtered, not broken | An app that pins its own certificate refuses the filter's; such traffic is blocked rather than passed through. |

## AI chat sites

| Site | On a filtered account | Notes |
|---|---|---|
| ChatGPT in the browser, signed out | supported | Answers get the account's language filter and content level as they stream; an answer that fails is replaced by a notice. Watched working in a real browser. See [AI answers](ai-filtering.md). |
| ChatGPT signed in, Claude in the browser | checked, not yet watched live | The same checks, written against the stream shapes those sites document. A stream the proxy cannot read is refused, not passed. |
| Claude Code, Codex | supported | Their answers from api.anthropic.com and chatgpt.com get the same checks; tool calls are checked whole and refused rather than rewritten. Watched working through the proxy. |
| Programs using the OpenAI, Anthropic, Gemini or an OpenAI-compatible API, on any host | checked, not yet watched live | The four API shapes are recognised event by event, and a request that names a model is read whatever the host. The program must trust the machine's certificate authority, as the developer tools below do. |
| Any other site that streams its answers as text | checked, not yet watched live | Every string that reads as prose gets the language filter and the stream is scored as a whole. A word split between two events is not caught. |
| Sites that answer over a WebSocket or a binary format (Grok uses gRPC) | not read | Only the sites the proxy knows are read over a WebSocket. |

## Developer tools

In "Filtered internet" mode the machine reads HTTPS with its own
certificate authority. Tools that use the system trust store work as they
are; tools that carry their own certificate bundle are pointed at the
system bundle by environment the image sets for every account, in login
shells (`/etc/profile.d/kosher-ca.sh`) and in the desktop session
(`/etc/environment.d/50-kosher-ca.conf`). The registries they fetch from
are reachable by accounts with Developer tools enabled, including
whitelist accounts with that switch. Machine update/CDN domains are not
implicit browsing permissions for an approved-sites account.

| Tool | Made to work by | Registry reachable |
|---|---|---|
| npm, npx, yarn, pnpm | `NODE_EXTRA_CA_CERTS` | registry.npmjs.org, registry.yarnpkg.com |
| bun | `NODE_EXTRA_CA_CERTS` | bun.sh, registry.npmjs.org |
| pip | `PIP_CERT`, `SSL_CERT_FILE` | pypi.org, files.pythonhosted.org |
| uv | `UV_NATIVE_TLS=1`, `SSL_CERT_FILE` | astral.sh, pypi.org, GitHub releases (Python builds) |
| Python `requests`, `httpx`, the `ssl` module | `REQUESTS_CA_BUNDLE`, `SSL_CERT_FILE` | whatever the program calls |
| gem, bundler | `SSL_CERT_FILE` | rubygems.org |
| cargo, rustup | `CARGO_HTTP_CAINFO`, `SSL_CERT_FILE` | crates.io, static.rust-lang.org |
| deno | `DENO_TLS_CA_STORE=system` | deno.land, jsr.io |
| go | system store (no change needed) | proxy.golang.org, sum.golang.org, go.dev |
| git | system store; `GIT_SSL_CAINFO` for builds with a bundled OpenSSL | github.com and its release hosts; with Developer tools on, SSH to GitHub, GitLab, Codeberg and Bitbucket |
| curl, wget | system store (no change needed) | — |
| nix, nix-shell, nix build | `ssl-cert-file` in `/etc/nix/nix.conf`; `NIX_SSL_CERT_FILE` for what a Nix shell brings | cache.nixos.org, channels.nixos.org, GitHub (nixpkgs and flakes) |
| devenv | ships as a launcher; the first run adds it to the account's own Nix profile from nixpkgs | devenv.cachix.org, and nix's |
| devbox | ships in the image, pinned by hash; uses the nix above | search.devbox.sh, and nix's |
| QEMU test machines of KosherOS | `kosherctl test-vm run` with **Test KosherOS in virtual machines** on; otherwise QEMU's user network, through the account's filter | the guest's own network: family DNS, addresses it resolved, not inspected ([details](content-filtering.md#developer-tools)) |
| Java (Maven, Gradle) | not set automatically | Fedora extracts a Java keystore at `/etc/pki/ca-trust/extracted/java/cacerts`; `JAVA_TOOL_OPTIONS` was left out because it prints a line on every JVM start. |

The environment points at the system bundle
(`/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem`), which contains the KosherOS
authority once inspection is set up and is Fedora's ordinary bundle
otherwise, so it is harmless on an account that is not inspected.

**AI tools and editors.** Claude Code, Codex, OpenCode, Gemini CLI,
Copilot (the command line and the desktop app), Aider, the GitHub CLI,
Cursor, Antigravity and Neovim are on the Store's Developer tools shelf.
Most of them have no Flatpak, so they come from upstream nixpkgs instead
of Flathub: an entry whose ref is `nixpkgs#<package>` is installed by
kosherd into the asking account's own Nix profile, as that account, under
the same approval rule as any other app. Nobody else's account sees it,
and an account on "No internet" cannot install one, because the Nix
daemon refuses it. The licence an unfree tool (Claude Code, Cursor,
Copilot) comes with is the publisher's and the person installing agrees
to it, as with a non-free app on Flathub. Claude's and Codex's desktop
apps are not here: neither publishes a Linux build.

**Languages and toolchains.** Nothing is baked into the image beyond the
Python the system itself runs on (with pip). Node.js with npm, pnpm,
Yarn and Bun; the newest Python, uv, Poetry and Pipenv; Rust through
rustup; Go; PHP and Composer; Ruby with gem and bundler; and Zig are on
the Store's Developer tools shelf, each from nixpkgs into the account's
own profile. A project that wants its own versions pins them in a
`devenv.nix` or a `devbox.json` and gets exactly those, on this machine
and the next; both tools are on every KosherOS machine. The registries
every toolchain fetches from are reachable from every account (the
table above), and the filter's certificate is trusted by each.

**Containers.** Podman is the container engine, rootless, and `docker` is
Podman's own shim, so a script or an extension that looks for `docker`
finds it; `podman-compose` reads compose files. A rootless container's
network is a process owned by the account, so what the container sends
is filtered exactly as the account is: a container on a whitelist
account reaches the approved sites and the registries and nothing else,
and a "No internet" account's containers have none. Every account has a
block of subordinate ids, so images carrying files of many owners unpack,
and the firewall maps that block to the account's own rules, so a
container running as another id (`--network=host`) is still filtered as
its owner. Inside every container the system bundle is put over the
bundle paths Debian, Alpine and Fedora images read, and the tools that
carry their own bundle are pointed at it, so HTTPS from a container works
on a filtered account as it does outside one. There is no Docker daemon:
its bridge leaves through the kernel with no owner to filter by.

**Dev Containers.** They work with Podman: the Dev Containers CLI is in
the Store, and so is Visual Studio Code from nixpkgs beside the Flatpak
one, because the Flatpak cannot reach the host's Podman from inside its
sandbox (Cursor from the Store is in the same position as the nixpkgs
VS Code). In the editor, point the extension at Podman
(`dev.containers.dockerPath`: `podman`) and give the project
`"runArgs": ["--userns=keep-id"]` so files in the workspace keep your
ownership. Devcontainer images come from Microsoft's registry, which is
reachable from every account like the other registries.

**Nix.** Every KosherOS machine has Nix, with flakes on, the way Fedora
packages it. The store is on `/var` (the rest of the system is read-only).
Builds run in the sandbox as the build users, and a build that fetches its
source gets the strictest filter among the accounts with developer tools on:
with one such account, exactly that account's filter. If one of them is on
approved sites only, a build may fetch only from the code forges, mirrors and
registries nixpkgs fetches from, that account's approved sites, and hosts an
administrator added with `kosherctl build-sources add`. A build refused a host
says so in its log, with the account whose setting refused it. An account whose
kind of internet is "No internet" cannot use the daemon at all. `devbox`
is in the image; `devenv` installs itself into your profile the first time
you run it, from nixpkgs, with devenv's own cache already trusted.

devenv's local proxy (`process.proxy.enable`, the `http://web.demo.localhost`
names) works as on any other machine: open `http://web.demo.localhost` or
`https://web.demo.localhost`, no port. Behind that it listens on a pair of
ports that are yours rather than on 80 and 443, which would need root
(`echo $DEVENV_PROXY_LISTEN` shows them), and your own visits to 80 and 443
on this computer go to it; devenv's own screen shows the addresses with
that port, and both work. For HTTPS, devenv's mkcert adds its local
certificate authority to your own browsers' certificate stores, so Firefox
trusts the pages; it is trusted for your account only. The pair is closed to
the other accounts on the computer. The proxy itself only talks to your own
processes; what they fetch from the internet goes through your filter as
usual.

### 1Password

Install **1Password** and **1Password CLI** from the Store. They come from
nixpkgs, not Flathub: 1Password's Flatpak cannot run its SSH agent or let
`op` use the app. In a terminal opened after the install, `op` is
`/run/wrappers/bin/op`, a copy KosherOS keeps with the group the app
trusts, so turning on **Settings → Developer → Integrate with 1Password
CLI** in the app lets `op` sign in through it. For the SSH agent, turn on
**Settings → Developer → Use the SSH agent**, and tell ssh where it is, in
`~/.ssh/config`:

```
Host *
    IdentityAgent ~/.1password/agent.sock
```

An SSH connection still goes only where the account's kind of internet lets
it.

The 1Password extension in Firefox talks to the app through the same kind
of copy, `/run/wrappers/bin/1Password-BrowserSupport`, which KosherOS keeps
once the app is installed. Turn on **Settings → Browser → Connect with
1Password in the browser** in the app. The Firefox that comes with KosherOS
works; a Flatpak browser from the Store cannot reach the app.

## Accounts and filtering

No presets ship. An account is in one of the family's own groups or in none; a group
is saved from a tuned account and every account in it follows when the group changes.
What an account gets by its kind of internet, before any group:

| Kind of internet | Web | Pictures | Language | YouTube | Apps |
|---|---|---|---|---|---|
| Filtered internet (the default for a new account) | adult, gambling, dating, social, video and more blocked | immodest hidden | replaced | strict; entertainment, gaming, music and Shorts blocked | chosen by the parent |
| Approved sites only | only an approved list of sites | none from the web | replaced | none | chosen by the parent |
| Basic protection | known bad sites blocked at DNS and by requested hostname, safe search forced | shown | left alone | moderate | can install approved apps |
| No internet | nothing | none from the web | replaced | none | chosen by the parent |
| No filtering | open | shown | left alone | open | can install approved apps |
| The first administrator | adult, gambling, dating and filter bypasses blocked | shown | left alone | open | can install approved apps |

An approved-sites account can switch on the ready-made **Torah study** and
**Email and files** lists instead of typing domains; see
[content filtering](content-filtering.md#ready-made-approved-site-lists).
The guest account takes any of these by the kind of internet it gets, and
is wiped at sign‑out.

## Time limits

A daily limit of active time and allowed hours on a weekly calendar, per
user account, with warnings before the time is up. Administrators are
never limited; the guest account is limited like any other. Both settings
are off until a parent sets them. See [time limits](time-limits.md).

## Hardware

| | |
|---|---|
| Architecture | x86_64 (Intel or AMD). Apple Silicon and other ARM computers are not supported. |
| Firmware | UEFI and legacy BIOS; Secure Boot works out of the box through Fedora's signed shim. |
| Disk protection | Encryption is chosen in the installer (off by default, recommended); an encrypted install gets a verified recovery key. Optional TPM2 unlock requires measured UEFI Secure Boot; legacy BIOS and unsupported TPMs use a disk passphrase. See [installation](install.md#6-set-up-your-family-and-test). |
| Memory and disk | see the provisional [system requirements](install.md#system-requirements) in the installation guide. |
| Picture checking | About 50 ms per picture on a current laptop CPU, 200–300 ms on four cores, near the limit on two: the filter hides pictures instead of checking them when the machine cannot keep up, and says so. See [pictures and video](media-filtering.md#running-on-the-familys-own-computer). |
| The advanced desktop (niri, Hyprland or Umbriel) | needs a real GPU; it does not run in a VM without one. |

## Updates

| Channel | Who | How it moves |
|---|---|---|
| `edge` | the maintainer's own machine, and testers | every merge that changes the image |
| `stable` | everyone else | a person promotes a version that has run well on edge |

A parent applies updates from the admin app, which can also move the
machine between channels and go back to the previous version. If an update
boots without the filter enforcing, the machine goes back on its own. See
[updates and channels](deployment.md).
