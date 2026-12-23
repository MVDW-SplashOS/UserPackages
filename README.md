# UserPackages

The apps of SplashOS: <https://usrpkg.splashos.com>, a Flatpak repository with everything on [Flathub](https://flathub.org), some of it changed for SplashOS, and packages that are only here. The Store app (SplashStore) and `flatpak` use it.

The server holds only what Flathub does not have. Every three hours, and on every push, the workflow takes Flathub's list of packages, puts ours in, signs it and uploads it. An app that is not ours is downloaded from Flathub: the server sends the computer on. It costs about 15 MB, plus our own packages.

## Adding a package

A folder in `packages/`, named after the app id, with a `package.yml`. There is one of each kind in `examples/`. `git push` builds and publishes it; removing the folder removes it from the list, and Flathub's own shows again if there is one.

**`kind: own`**: an app that is not on Flathub, or one that replaces Flathub's altogether. The Flatpak manifest `<app id>.yml` and what it needs are in the same folder. The Store shows the app's own metainfo.

**`kind: tweak`**: Flathub's finished build with small changes. Nothing is compiled and only the changed files take space, also for an app of a gigabyte. Use this one when you can.

```yaml
kind: tweak
note: Has no access to the network     # shown in the Store
permissions:                           # added, or with ! taken away
  shared: ["!network"]                 # also: sockets, devices, features, filesystems
  talk: ["org.freedesktop.Flatpak"]    # session bus names; also: own
  environment: { NAME: "value" }
remove:                                # files or folders inside the app
  - files/share/locale/fr
```

Files in `overlay/` go over those of the app: `overlay/files/share/…` is `/app/share/…`.

**`kind: patch`**: built again from [Flathub's sources](https://github.com/flathub), with `patches/*.patch` applied to the app's repository there. To patch the app itself, let the patch add a patch file and name it in the manifest's `sources`. This takes the space of the whole app.

`tweak` and `patch` are made again by themselves when Flathub updates the app. When a patch no longer fits, the workflow fails and says so, the others go on, and the last good build stays: **that app then gets no updates, security ones included, until the patch is mended**.

**`kind: tools`**: commands for the terminal: a compiler, say. They are in the freedesktop SDK and its extensions, which computers get from Flathub; the package only says which `extension` (if any) and which `commands`, and is a few kilobytes. `packages/com.splashos.Rust` is one. The folder also has the icon as `64.png` and `128.png`.

```yaml
kind: tools
name: Rust
summary: Build Rust programs with Cargo
description: The Rust compiler and Cargo.
extension: rust-stable
commands: [rustc, cargo]
license: Apache-2.0 OR MIT
```

A folder `files/` next to it goes into the app as it is; that is how `com.splashos.Headers` is made.

What you build has the folders of its libraries in it (an rpath: `~/.local/share/headers` and Flatpak's runtime), so it starts on this computer without the tools. For a program to give away, set another with `-Wl,-rpath,…` or `patchelf`; other systems need to have the libraries themselves.

Every installed extension is there for all of them: `make` from `com.splashos.Gcc` finds `cargo` when Rust is installed too. They see your files, as a compiler must. A new SDK is one line in `tools/usrpkg.py`; `tests/tools.sh` then tries every command.

**`kind: debian`**: a program for the terminal out of Debian's stable release, with the libraries it needs. Nothing is compiled. Debian's signature is checked, and when Debian has a newer version, for a security fix say, the package is made again by itself.

```yaml
kind: debian
name: fd
summary: Find files by name
description: A simple and fast find.
packages: [fd-find]                    # and what they need
commands: [{ fd: fdfind }]             # or just [tree]; { 7z: lib/7zip/7z } is /usr/lib/7zip/7z
system: true                           # runs outside of the sandbox, see below
environment: { FD_DATA: "@app@/share/fd" }     # @app@ is the folder of the package
arguments: { fd: ["--hidden"] }        # always given
category: Utility                      # or Network, System, Development, Office, Graphics, AudioVideo
license: MIT
```

Without `system` it runs in the sandbox, sees your files and the network, and can have `permissions` like a `tweak`. The path `/usr/share/x` inside its files becomes `/app/share/x` if the package has it. With `system: true` it runs on SplashOS itself. That is for what is useless in a sandbox: it shows processes or devices, starts other programs, or edits files of the system. It then has the permission to talk to `org.freedesktop.Flatpak`, which says the same, and the Store shows that. Paths are not changed there: give the program its data with `environment` or `arguments`. For what needs an administrator: `pkexec tcpdump`.

`remove` takes files out (`usr/share/x`), `replace: { "usr/lib/*/libx.so.*": { "/usr/sha": "/app/sha" } }` changes text in them to other text of the same length, `symbol` is the text on the icon, `files/` goes into the app as it is. The code is `tools/debian.py`, `tests/test_debian.py` tests it without a network.

`branch: stable` is the default for all kinds.

### Headers

`com.splashos.Headers` is the command `headers`: `headers add gtk4`, `headers add SDL2/SDL.h`, `headers find`, `list`, `files`, `remove`, `update`. Headers are not Flatpaks. They come from the `-dev` packages of Debian's stable release, whose signature is checked, into `~/.local/share/headers`, without root. The compilers look there by themselves: include and library folders, pkg-config, CMake and aclocal. What the runtime has already is not fetched again, and the C library, compilers and graphics drivers are never taken from there.

The release is `SUITE` in `packages/com.splashos.Headers/files/bin/headers`; its C library must not be newer than the one of SplashOS. `tests/test_headers.py` tests it without a network.

### Commands

On SplashOS every installed app is a command by its short name (`chromium` for `org.chromium.Chromium`) and by that of its program (`code`). An app of `kind: own` can declare others in its manifest:

```yaml
finish-args:
  - --metadata=X-SplashOS=commands=one;two;
```

What the system has itself is never replaced, except for build tools. See `flatpak` in BuildScripts.

## The front page of the Store

`stories/*.yml` are the large cards: `title`, `summary`, `apps`, and optionally `kicker` (the line above the title), `text`, `color` and `banner`. A banner is a PNG in `stories/art`, 1600 × 800, drawn from the SVG beside it (`rsvg-convert -w 1600 x.svg -o x.png`). Keep the left half quiet, for the words, and what matters away from the edges: the Store cuts them off to fit. The charts come from Flathub and the ratings from [ODRS](https://odrs.gnome.org), through `store/front.json`.

`videos.yml` gives an app a video, which its page shows before the screenshots. Only add what the app's own makers published.

## Server

Static files over SFTP; nothing runs there. The web server sends files it does not have on to Flathub. These lines in the `<VirtualHost>` of the site do that (Apache, `mod_rewrite`):

```apache
RewriteEngine On
RewriteCond %{DOCUMENT_ROOT}%{REQUEST_URI} !-f
RewriteRule ^/((?:objects|deltas|delta-indexes)/.+)$ https://dl.flathub.org/repo/$1 [R=302,L]
```

On a server with `AllowOverride FileInfo` the `.htaccess` the workflow uploads is enough. `tests/live.sh` says whether it works.

Secrets of this repository: `SPLASHOS_SFTP_USER` and `SPLASHOS_SFTP_PRIVATE_KEY`, and `USRPKG_GPG_KEY`, the key everything of ours is signed with. Computers trust that key: when it is lost, every computer must add the repository again.

## Tests

`python3 -m unittest discover -s tests`, and `tests/trial.sh`, which goes the whole way with the examples: build, sign, serve, install. `tools/setup.sh` installs what they need on Ubuntu.
