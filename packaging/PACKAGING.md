# Packaging

Three build paths, one tree. Everything delegates to `install.sh`, which
installs the app to `<prefix>/lib/pipewire-virtual-device-manager`, a
launcher symlink in `<prefix>/bin`, and a desktop shortcut in
`<prefix>/share/applications` — so a package built with makepkg and a
manual `sudo ./install.sh` produce byte-identical `/usr` trees.

| File | Builds | Version |
| --- | --- | --- |
| `PKGBUILD` (repo root) | the folder it sits in — a git checkout or an extracted tarball, no network | git tag/history when available, else `pvdm/version.py` |
| `packaging/PKGBUILD-release` | the tagged GitHub archive, checksummed | fixed `pkgver` |
| `install.sh` | same tree, without pacman | — |

## Building a package from source

```sh
cd pipewire-virtual-device-manager    # any copy of the tree
makepkg -si
```

Missing dependencies are resolved through pacman. The version comes from
git when the tree is a checkout (a `vX.Y.Z` tag when present, else
`r<commit count>.<short hash>`), and from `pvdm/version.py` otherwise.
`pacman -R pipewire-virtual-device-manager` removes the result.

## Building a release package

1. Set the version in `pvdm/version.py` (`relVersion = "0.6.0"`,
   `isRelease = True`) and commit.
2. Tag and push:

   ```sh
   git tag v0.6.0 && git push origin main --tags
   ```

3. Build from the tagged archive:

   ```sh
   mkdir release && cd release
   cp ../packaging/PKGBUILD-release PKGBUILD
   sed -i 's/^pkgver=.*/pkgver=0.6.0/' PKGBUILD
   updpkgsums                 # fetches the tag archive, fills in sha256sums
   makepkg -s
   ```

4. Attach the resulting `pipewire-virtual-device-manager-0.6.0-1-any.pkg.tar.zst`
   to the GitHub release. GitHub generates the source archive for the tag
   automatically, so no tarball needs to be attached.

Install a release package on the target machine:

```sh
sudo pacman -U pipewire-virtual-device-manager-0.6.0-1-any.pkg.tar.zst
```

## Manual install / uninstall (no pacman)

```sh
sudo ./install.sh
sudo ./install.sh uninstall
```

`PVDM_PREFIX` overrides the prefix (`/usr` by default); `DESTDIR` stages
the install into a package build root — which is exactly how both
PKGBUILDs install, hence the identical trees.

## AUR

Neither PKGBUILD here can be submitted to the AUR as-is: an AUR package
must fetch its own sources, while both of these build the local tree.
An AUR variant swaps the root PKGBUILD's empty `source=()` for a git
source:

```sh
makedepends=('git')
source=("git+$url.git")
```

with a `pkgver()` reading the clone in `$srcdir`. `makepkg --allsource`
then produces the `.src.tar.gz` that AUR uploads consist of.

## Verified build lanes

- Root PKGBUILD in a git checkout → `pipewire-virtual-device-manager r13.f51817b-1`
- Root PKGBUILD in an extracted archive (no git) → `pipewire-virtual-device-manager 0.6.0-1`
- Release PKGBUILD against a tag archive → `pipewire-virtual-device-manager-0.6.0-1-any.pkg.tar.zst`
- Manual `install.sh` vs extracted package: identical file list and content
