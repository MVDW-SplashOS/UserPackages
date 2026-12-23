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

`branch: stable` is the default for all kinds.

## The front page of the Store

`stories/*.yml` are the large cards: `title`, `summary`, `apps`, and optionally `kicker` (the line above the title), `text` and `color`. The charts come from Flathub and the ratings from [ODRS](https://odrs.gnome.org), through `store/front.json`.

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
