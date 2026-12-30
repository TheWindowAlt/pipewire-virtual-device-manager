# PKGBUILD for PipeWire Virtual Device Manager.
#
# Build a package from a release tarball or a local copy of the source tree:
#     makepkg -s
# For an AUR release, publish the source at the URL below (or point
# source() at your git remote) and replace the checksum with `makepkg -g`.

pkgname=pipewire-virtual-device-manager
pkgver=0.6.0
pkgrel=1
pkgdesc="Qt front-end for managing PipeWire combine sinks and per-device filter chains"
arch=('any')
url="https://github.com/thewindowstreamz/pipewire-virtual-device-manager"
license=('MIT')
depends=(
    'python'
    'python-pyqt6'
    'pipewire'
    'wireplumber'
    'libpulse'          # pactl
)
optdepends=(
    'lilv: LV2 filter plugin listing and native UIs'
    'lsp-plugins: Linux Studio Plugins filters'
    'calf: Calf Studio Gear filters'
)
makedepends=()
source=("$pkgname-$pkgver.tar.gz")
sha256sums=('SKIP')

package() {
    cd "$pkgname-$pkgver" 2>/dev/null || cd "$srcdir/$pkgname"
    PVDM_PREFIX=/usr DESTDIR="$pkgdir" sh install.sh
}
