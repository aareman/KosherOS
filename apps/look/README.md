# Look

Your own desktop, chosen by you. Open to every account, no
password.

Here a person picks which desktop they use: Classic (a taskbar and an
Apps button), Tiling (PaperWM's scrolling row), or Advanced (the Noctalia
shell in a separate session). With Advanced chosen, they also pick what
Noctalia runs on: niri, Hyprland or Umbriel, from the ones installed. The choice is a preference, not a protection: the filter is
per account at the network layer and does not care which program draws
the windows, so the person picks for themselves. The app calls
`SetMyLayout` on `org.kosherlinux.Daemon1.Profiles`, gated by
`org.kosherlinux.set-own-desktop`, which every active local user holds
with no prompt; the daemon takes the account from the D-Bus connection,
so nobody can choose for anybody else. Classic and Tiling are applied to
the running session straight away (`kosher-layout --layout`); Advanced
is a different session and waits for the next sign-in. The compositor is
kept the same way, through `SetMyCompositor`, and the sign-out button
leaves whichever session is running: GNOME, niri, Hyprland or Umbriel.

The glass: the blur behind the taskbar and the windows on or off, how
much, and how see-through the windows are, with a way back to the
POM OS look. All of it is written into Blur My Shell's own settings
for this account. The rest of
the taskbar is tuned in its own settings, a right-click on the bar away.

**Wallpaper and color** previews six built-in scenes. Pick a hue to recolor
the fruit and the desktop together, or match the accent to the original.
Apply renders a local copy of a selected scene for this account. On Noctalia,
choose Current wallpaper to change the app hue while keeping each display’s
picture. Personal photos, dark mode and text size stay in the desktop settings. See the [desktop guide](../../docs/desktop.md).

```sh
kosher-look
```
