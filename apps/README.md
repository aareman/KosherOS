# Desktop applications

These six GTK apps ship with POM OS. Each directory has a Python package
under `src/`, tests under `tests/` and its launch commands in `pyproject.toml`.

| To change | Start here | Command |
|---|---|---|
| Family accounts and protections | [Admin](admin/src/kosheradmin/detail.py) | `kosher-admin` |
| Wallpaper, color and desktop choice | [Look](look/src/kosherlook/appearance.py) | `kosher-look` |
| The signed-in person's rules | [My Filter](myfilter/src/koshermyfilter/app.py) | `kosher-my-filter` |
| First boot and the first administrator | [Setup](setup/src/koshersetup/app.py) | `kosher-setup` |
| Browsing and installing software | [Store](store/src/kosherstore/app.py) | `kosher-store` |
| The first sign-in tour | [Welcome](welcome/src/kosherwelcome/app.py) | `kosher-welcome` |

Run `just test-app look` from the repository root. Substitute another directory
name to test that app. Each suite uses [a private display](gtk_test_support.py).
Run `just admin-demo` or `just store-demo` to explore a sample family.

Keep presentation and interaction here. For a privileged operation, follow
the [daemon client](../services/kosherd/src/kosherd/client.py) into
[the device services](../services/). A button's visibility is a usability
choice. The daemon enforces permissions.
