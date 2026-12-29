# Code signing and desktop packaging (frozen)

> **Frozen.** Not developed or checked in this version.

Pushing a `v*` tag runs `.github/workflows/release.yml`, which builds zip files for Windows, macOS
and Linux with PyInstaller (`autoapply.spec`).

These builds are **not signed**. The workflow has no signing step. The earlier signing setup
applied to the Electron installers, which were removed in 2.4.1.
