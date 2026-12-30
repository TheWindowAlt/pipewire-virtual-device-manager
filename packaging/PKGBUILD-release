# Release PKGBUILD for PipeWire Virtual Device Manager.
#
# Builds a package from the local source tree with a fixed version, unlike
# the PKGBUILD in the repository root (which derives the version from git).
# Cut a release like this:
#
#   1. Set pkgver= below to the new version and commit
#   2. Tag and push:           git tag $pkgver && git push --tags
#   3. Build from the tree at the tag:
#      git checkout $pkgver   (or extract the tag archive), then
#      cp packaging/PKGBUILD-release PKGBUILD && makepkg -s
#      and switch back to main afterwards
#   4. Attach the resulting .pkg.tar.zst to the GitHub release
#
# No sources are fetched: build the tree you are in, so make sure it is the
# tag you mean (no stray working-tree changes).

pkgname=pipewire-virtual-device-manager
pkgver=0.6.0
pkgrel=1
pkgdesc="A basic PySide6 app for managing virtual PipeWire audio sinks, used to play audio on multiple devices at once."
arch=('any')
url="https://github.com/TheWindowAlt/pipewire-virtual-device-manager"
license=('MIT')
depends=(
    'python'
    'pyside6'
    'pipewire'
    'wireplumber'
    'libpulse'
)
optdepends=(
    'lilv: LV2 filter plugin listing and native UIs, needed for LV2 filter support'
    'lsp-plugins: Linux Studio Plugins filters'
    'calf: Calf Studio Gear filters'
)
# The sources are the folder this file sits in; nothing is fetched
source=()
sha256sums=()

package() {
    cd "$startdir"
    PVDM_PREFIX=/usr DESTDIR="$pkgdir" sh install.sh
}
