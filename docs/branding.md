# The POM OS identity

The mark pairs a cut pomegranate with a smaller whole fruit. The wordmark reads
**POM OS**. We keep **powered by Fedora** alongside the product name where
we describe the base system. Older releases used the name KosherOS.

## Artwork

Edit `branding/pom.svg` and export a transparent 1024-pixel-wide `branding/logo.png`.
The individual seed paths carry their positions for the boot animation. Run
`python3 scripts/render-pom.py` with Inkscape and Pillow to regenerate the frames.
The script bakes a soft highlight into 24 small images, played forward and backward
on a plum background. The disk password prompt pauses the motion. Progress runs
independently, so the computer can finish starting at any point in the loop.

The six pictures in `branding/wallpapers/` include a still life, a dark cut fruit,
a branch, an orchard, a macro and an abstract glass scene. [Look](desktop.md#wallpaper-and-color)
renders color changes from those originals for each account. The shared startup,
installer and sign-in screens always use the classic colors.

The outlined lettering lives in `branding/wordmark.svg`. Its transparent export
is `branding/wordmark.png`. At image build, `branding/rasters.py` creates the sign-in artwork, the Admin icon,
the Apps grid, the GRUB theme and the wallpaper gallery. It crops the default
picture for six screen shapes, keeping the fruit on the right visible.
Preview the output locally with
`python3 branding/rasters.py --src branding --out build/branding`.

## Compatibility

User-facing names change while the app IDs, service names, policy storage,
certificate paths and signed image channel stay the same. The system keeps
Fedora's ID and version and the original variant identifier. A new installation
uses `pom-os` as its default hostname. The new ISO name uses `POM-OS` without spaces.

## The GRUB menu

The recovery menu is normally hidden. Press Esc on UEFI or hold Shift on BIOS
during the one-second startup window to see it. Its theme is
loaded by a configuration snippet that bootupd concatenates
into the boot configuration at install.

The theme has to be readable before the OS is up, and that differs by
firmware, so it is installed twice. For UEFI it lives under the EFI
component directory bootupd copies onto the EFI system partition, with its
own copy of the font. For BIOS it takes the name of the one theme
directory GRUB's installer copies onto the boot partition. If neither the
theme nor a font is found the snippet changes nothing and the plain menu is
shown. Under Secure Boot GRUB will not load modules from disk, but the
graphics, PNG and video modules are built into Fedora's signed loader, so
the theme works there too.

This has not yet been seen on a booted machine.

## The installer

The installer ISO comes out of the image builder wearing Fedora's branding,
which broke the illusion at the first thing a new owner sees. Anaconda has
a hook for this, and `just iso` uses it: after the ISO is written, a small
product image is built and placed on it, with the boot records replayed so
it still boots on BIOS and UEFI, and the result is named
`POM-OS-<version>-<arch>.iso`. The version comes from the git tag, which
is the version everywhere.

The installer's initramfs finds that image on the install media and copies
it over the installer's root before Anaconda starts, so it replaces three
things:

- the build stamp Anaconda reads its product name and version from, so
  the welcome screen says POM OS;
- a configuration drop-in that points at the POM OS stylesheet and
  hides every hub screen the kickstart already answers: keyboard,
  language, time zone, network, source, software. The kickstart's time
  zone is a placeholder; the first-boot wizard asks where the computer is
  and sets the real one. The disk question
  answers itself when the machine has exactly one internal drive that is
  not the installer stick, so the hub arrives complete and the install is
  a single Begin Installation button; with two or more candidate disks the
  installer asks, so a second drive is never wiped unseen;
- the stylesheet, a plum sidebar and top bar with the mark at the top of
  the sidebar, and the logo.

A unit test builds the archive, reads it back with the system cpio, and
rehearses the injection on a stand-in ISO. The branded installer has not
yet been seen booted; that needs `just iso` and `just boot-iso`, which
need sudo.
