# Try POM OS on a spare computer

Use a Windows PC or a Mac to prepare an installer USB, then install POM OS on a separate Intel or AMD PC. You do not need to know Linux commands to follow these steps once you have the installer file.

!!! warning "Early testing only"

    POM OS is pre-alpha. Use a spare computer and back up anything you want to keep. Installation replaces the operating system and erases the selected destination disk. Preparing the USB also erases everything on that USB.

!!! info "Installer availability"

    Only use a release that includes a verified installer link. GitHub's source archives cannot start a computer. If no installer is available, [ask about testing](https://github.com/aareman/pom-os/issues/new). Developers can use the [build instructions](contributing.md#the-loops).

## System requirements

These are **provisional requirements for early testing**, not a tested minimum. The lower column is [Fedora Workstation's own baseline](https://fedoraproject.org/workstation/download/); the recommended column is planning headroom for picture checking, browser tabs, apps and updates, not a measured threshold. Nobody has yet run a full installation and everyday use on a machine at the minimum.

| Part | Minimum to plan an early test | Recommended for family testing |
|---|---|---|
| Computer | Intel or AMD PC with a 64-bit x86_64 processor and at least 2 cores | A recent Intel or AMD x86_64 PC with at least 4 cores |
| Memory (RAM) | 4 GB | 8 GB or more; consider 16 GB for heavier multitasking |
| Internal storage | A disk with at least 40 GB capacity dedicated to POM OS | A 128 GB or larger SSD |
| Graphics | Graphics supported by Fedora's GNOME desktop | Supported integrated graphics are a reasonable starting point; the advanced desktop needs working GPU acceleration |
| Startup firmware | USB boot with UEFI or legacy BIOS | UEFI |
| Network | Internet access for obtaining the installer, updates and online apps | Ethernet for initial setup if Wi-Fi support is uncertain |

**Apple Silicon and other ARM computers are not supported.** This guide installs on an Intel/AMD PC. A Mac of either kind can be the computer you prepare the USB on.

Picture checking is slow on two cores; when the filter cannot keep up it hides pictures instead of checking them and says so in Protection. [Pictures and video](media-filtering.md#running-on-the-familys-own-computer) has the measurements and [what works](supported.md#hardware) the other hardware limits.

## What you need

- A spare Intel/AMD computer that meets the provisional requirements above, with its power supply.
- A Windows PC or Mac with internet access to prepare the USB. This can be a different computer from the one receiving POM OS.
- An empty USB drive. Plan on 16 GB or larger, **but check the installer file size and the release's requirements before buying or using one**. No final minimum USB capacity has been verified for a published installer yet; the image must fit on the drive. A 32 GB USB 3 drive gives more headroom.
- The official POM OS `.iso` installer file. An ISO is the file the USB-writing app turns into an installer.
- A backup of every file you want to keep from the spare computer and the USB drive.

This is an installation guide, not a way to try a live desktop without changing the spare computer. It also does not cover installing alongside Windows.

## 1. Get the installer

<!-- stable-download -->

For testing, look for **Edge** on the [release history](releases.md). Each Edge installer follows testing updates. Use its matching checksum and signature on that same entry.

Open [POM OS releases](https://github.com/aareman/pom-os/releases) and read the notes for the build you intend to test. If an installer is supplied, download its **x86_64 ISO** and follow any verification instructions supplied with that release. Keep it in Downloads so you can find it easily.

If the release has no ISO, stop here and request one from the project. Do not substitute the standard Fedora installer: it installs Fedora, not POM OS.

### Verify the download

For a specific version, look for **Download the x86_64 installer** in the release notes. The link goes to `downloads.pom-os.com`. Check the file size and minimum USB capacity
listed beside it. Download `SHA256SUMS` and `SHA256SUMS.bundle` from the
same release's GitHub assets. Keep all three files together.

With [Cosign](https://docs.sigstore.dev/cosign/system_config/installation/)
installed, run this command in that folder to authenticate the checksum file.

```sh
cosign verify-blob --bundle SHA256SUMS.bundle --certificate-identity https://github.com/aareman/pom-os/.github/workflows/release-stable.yml@refs/heads/master --certificate-oidc-issuer https://token.actions.githubusercontent.com SHA256SUMS
```

After Cosign confirms the signature, check the ISO itself. On macOS run
`shasum -a 256 -c SHA256SUMS`. On Linux run `sha256sum -c SHA256SUMS`.
On Windows, open PowerShell and run `Get-FileHash .\*.iso -Algorithm SHA256`.
Compare the hash for your file with the first value in `SHA256SUMS`, ignoring
letter case. Stop if either check fails.

## 2. Install the USB-writing app

Use [Fedora Media Writer from its official releases](https://github.com/FedoraQt/MediaWriter/releases). It can write a custom ISO, including one you already downloaded. See [Fedora's custom-image instructions](https://fedoraproject.org/wiki/User:Pfrields/FMW_instructions_for_other_ISO).

### On Windows

Download the Windows installer for Fedora Media Writer, open it, and follow its setup prompts. Then open Fedora Media Writer from the Start menu.

### On a Mac

Download the macOS disk image for your Mac's processor: Apple Silicon/ARM64 or Intel/x64. Open the `.dmg`, copy Fedora Media Writer into Applications, and open it there. Check the app's [current macOS requirements](https://github.com/FedoraQt/MediaWriter/blob/main/MAC.md) if it does not run on your Mac.

The USB-writing app must match the Mac you are using; the POM OS ISO is the same x86_64 file either way.

## 3. Write the USB

1. Disconnect other removable drives so they cannot be selected by mistake. Insert the empty USB you intend to erase.
2. In Fedora Media Writer, choose the option to use a **custom image** or a file already on your computer. Wording can vary between versions.
3. Select the POM OS `.iso` from Downloads. Do not select a Fedora edition from the catalogue.
4. Choose your USB by its name and capacity. Check this carefully: the selected USB will be erased.
5. Start writing and wait for the app to finish writing and checking the drive. Do not unplug it during this process.
6. Eject the USB safely. If Windows or macOS offers to format or initialize it afterwards, cancel: the installer has already been written.

Copying the ISO onto the USB in File Explorer or Finder does not create an installer. The USB-writing step is required.

## 4. Start the spare computer from the USB

1. Shut down the spare computer. Disconnect other external drives and connect its power supply.
2. Plug in the installer USB and turn on the computer.
3. Open the one-time boot menu using the key in your computer manufacturer's instructions. It is often F12, F9 or Esc, but varies by model. Search for your exact model and “boot menu” if unsure.
4. Choose the USB drive. If a UEFI entry is offered, use it on a UEFI computer.

If Windows starts, the computer booted from its internal disk. Restart and try the boot menu again. If the USB is not listed, try a different port and consult the manufacturer's USB-boot instructions. A Secure Boot rejection or a missing disk is a problem to report; do not change firmware security settings blindly.

## 5. Install on the spare computer

The POM OS installer uses Fedora's Anaconda installer with a simplified setup screen.

**Check the installation destination before choosing “Begin Installation.”** When there is one eligible internal disk, the installer shows that disk as the destination and waits: open **Installation Destination**, confirm it, and choose **Done**. If the disk already holds something, Anaconda shows what it will erase and asks you to confirm. Nothing is written until you choose Begin Installation. Beginning installation erases that disk, including Windows and personal files.

If the computer has more than one eligible disk, open **Installation Destination**, identify the intended disk by its model and capacity, and review the selection. If you cannot confidently identify it, stop and ask for help. Do not select extra disks to make an error disappear.

After you confirm the destination and start installation, keep the computer plugged in and wait for completion. On restart, remove the USB when prompted or once installation has finished, so the computer boots from its internal disk.

POM OS uses the whole of the disk it was installed on. The installer itself sets aside 70 GB; the first start after installation extends that to the rest of the disk, so a larger drive is not left half empty.

## 6. Set up your family and test

Encrypting the disk is off unless you choose it, and we strongly
recommend it: if the computer is lost or stolen, nobody can read what is
on it without the password. Tick the installer's encryption box when you
choose the disk, and pick a disk password. Keep that password: the
computer asks for it at every start until automatic unlock is set up, and
it still works afterwards.

The first start runs the POM OS setup wizard. Check the time zone it shows (it guesses from your internet connection; search for your city if it is wrong), then create the administrator account and review the optional guardian and device-security steps. A guardian is a second person who approves changes to accounts and filtering, with a password or with an administrator account of their own. Connect to your network when requested.

For an encrypted disk, setup asks for the installer passphrase and makes
a separate recovery key. Write all eight groups somewhere outside this
computer, then enter the key from your written copy to verify that it
opens the disk. The wizard clears the displayed key after verification;
it cannot show it again later. Your original disk passphrase still works.
An interrupted setup can resume, and generating another unsaved recovery
key does not remove the original passphrase.

After verifying the recovery key, a supported computer offers **Use this
computer’s TPM to unlock the disk**. This is optional. Select it, enter the
disk password or recovery key, and choose **Save unlock choice**. Finish
setup, then restart and enter the disk password once more. This lets
POM OS enroll the final boot configuration, including its new boot-menu
password. Subsequent unchanged boots unlock automatically. Without a
supported TPM and measured Secure Boot, the disk stays encrypted and asks
for its passphrase at startup.

Keep the recovery key even when automatic unlock works. Changing firmware,
Secure Boot settings, boot options, or the OS deployment can make the TPM
refuse automatic unlock. Enter the saved passphrase or recovery key to
start the computer. After confirming that the change was intended, an
administrator can run `kosherctl disk-tpm enroll` to authorize the current
boot; the guardian's approval is also required when there is a guardian.
`kosherctl disk-tpm status` reports the enrollment. Do not re-enroll an
unexpected boot change before investigating it.

Automatic unlock is bound to this computer. Moving the disk to another
laptop, clearing the TPM, or booting another operating system requires the
saved passphrase or recovery key. It does not encrypt an existing plain
disk.

If the disk is unencrypted, setup says so. An update cannot encrypt an
existing installation in place: to encrypt it later, back up the files
and reinstall with encryption ticked. Keep Secure Boot on
and protect the firmware and boot menu as described by the wizard.

Start with a sample account and a few tasks: open the Store, try a site you normally use, review the account's settings in My Filter, and check Protection in the admin app. Add family accounts and choose their settings as you become comfortable with the system.

If something goes wrong, record the computer model, the POM OS version shown in Updates or Settings → About, and what you did just before it happened. [Report your experience](https://github.com/aareman/pom-os/issues/new); screenshots help, but remove passwords and personal information. See [reporting a problem](contributing.md#reporting-a-problem) for more detail.

## For developers

If you want to build an installer, run the apps without installing, or test in a virtual machine, use [developer setup and testing](contributing.md#setting-up). Those instructions remain separate from this USB guide.

## What has been verified

This guide follows the repository's installer configuration and first-boot flow, plus Fedora Media Writer's published instructions. The USB-writing and installation sequence has **not yet been rehearsed end to end for a published POM OS ISO**.
