# Startup Control

Startup Control is a local macOS menu-bar app for inspecting and toggling
LaunchAgent and LaunchDaemon jobs. Its interface runs in the default browser,
but the HTTP service only listens on the loopback interface.

The project is intentionally small: a native Swift launcher starts a Python
standard-library service and opens a local dashboard. It has no third-party
runtime packages.

## Requirements

- macOS 13 or newer
- Xcode Command Line Tools, including the macOS SDK and `/usr/bin/python3`

The native launcher invokes `/usr/bin/python3`. On systems where that path is
not available, install the Apple Command Line Tools before building or
running the app.

## What it does

- Reads user and system launchd plist metadata.
- Shows enabled, disabled, loaded, and not-loaded states where macOS exposes
  that information.
- Disables or enables jobs that the local user is allowed to control.
- Requests macOS administrator authorization for system daemons instead of
  installing a persistent privileged helper.
- Shows macOS background-task records that the app cannot directly modify and
  links to the relevant system settings where available.

It does not manage every login item in macOS. System policy can make an item
read-only or prevent a change even when its plist is visible.

## Build and run

Build an ad-hoc signed local application under `dist/`:

```bash
zsh scripts/build_app.sh
open "dist/Startup Control.app"
```

The generated application is ignored by Git. Attach a built application to a
GitHub release when distributing a binary; keep compiled output out of source
commits.

## Local security boundary

- The dashboard server binds to `127.0.0.1`.
- Requests must use an allowed loopback `Host` value.
- State-changing requests require a random per-process token.
- Responses use a restrictive Content Security Policy and frame denial.
- The dashboard does not return full `ProgramArguments` arrays, reducing the
  chance that command-line secrets are displayed or saved in reports.
- The app does not install a permanent root helper.

These controls reduce exposure of the local dashboard. They are not a sandbox
for the user account running the app, and a system administrator can still
inspect launchd configuration directly.

## Test

The tests replace launchctl and parsing inputs with deterministic fixtures;
they do not change real startup items.

```bash
/usr/bin/python3 -m unittest discover -s tests -p 'test_*.py' -v
```

## Source layout

- `src/control.py`: plist inspection, state classification, and toggle logic
- `src/static/`: local HTML, CSS, and JavaScript dashboard
- `native/StartupControl.swift`: menu-bar launcher and lifecycle
- `resources/`: application metadata and icon
- `scripts/build_app.sh`: self-contained local application build
- `tests/`: parser and toggle-planning tests

## Status

This is the initial public release, version 1.0.0. It targets LaunchAgent and
LaunchDaemon behavior available on the stated macOS version. Test on a
noncritical account before using it to change important jobs.

## License

MIT. See [LICENSE](LICENSE).
