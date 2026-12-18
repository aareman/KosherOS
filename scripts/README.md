# Developer tools

Start with `just --list` at the repository root. The [Justfile](../Justfile)
sets up the commands that use these tools.

| Task | Source |
|---|---|
| Build and publish documentation | [Site builder](build-docs.py), [download links](site_installer.py) |
| Choose tests for a change | [Test selection](pr_test_select.py), [VM runner](pr-test.py), [guest suites](vm-tests/) |
| Try local changes on a running VM | [Deploy](deploy.sh) |
| Update filtering data | [List builder](build-lists.py), [category fetcher](fetch-categories.py), [list checks](list-sweep.py) |
| Trace a release | [Version calculation](version.py), [publication](publish-releases.py), [notes](release-notes.py) |
| Trace an ISO | [Branding](brand-iso.py), [storage](installer_r2.py), [signed files](installer-assets.sh) |

The [GitHub workflows](../.github/workflows/) define when these run.
