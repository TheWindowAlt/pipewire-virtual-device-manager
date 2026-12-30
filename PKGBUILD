# PKGBUILD for PipeWire Virtual Device Manager (builds the latest commit).
#
# Pulls the default branch straight from GitHub; the version is derived
# from the git history by pkgver() (a "vX.Y.Z" tag, when present, is used
# as the base, otherwise the commit count and hash). Build with:
#     makepkg -s

pkgname=pipewire-virtual-device-manager-git
pkgver=0.6.0
pkgrel=1
pkgdesc="A basic PyQt6 app for managing virtual PipeWire audio sinks, used to play audio on multiple devices at once."
arch=('any')
url="https://github.com/TheWindowAlt/pipewire-virtual-device-manager"
license=('MIT')
depends=(
    'python'
    'python-pyqt6'
    'pipewire'
    'wireplumber'
    'libpulse'
)
optdepends=(
    'lilv: LV2 filter plugin listing and native UIs, needed for LV2 filter support'
    'lsp-plugins: Linux Studio Plugins filters'
    'calf: Calf Studio Gear filters'
)
makedepends=('git')
provides=('pipewire-virtual-device-manager')
conflicts=('pipewire-virtual-device-manager')
source=("git+$url.git")
sha256sums=('SKIP')

pkgver() {
    cd "$srcdir/pipewire-virtual-device-manager"
    # vX.Y.Z tags become 0.6.0, vX.Y.Z-3-abcd123 becomes 0.6.0.r3.abcd123;
    # without tags the commit count and short hash are used. The pipe to
    # sed would swallow git's exit status, so the tag check is explicit
    if git describe --tags --long >/dev/null 2>&1; then
        git describe --tags --long | sed 's/^v//;s/\([^-]*-g\)/r\1/;s/-/./g'
    else
        printf "r%s.%s" "$(git rev-list --count HEAD)" \
            "$(git rev-parse --short HEAD)"
    fi
}

package() {
    cd "$srcdir/pipewire-virtual-device-manager"
    PVDM_PREFIX=/usr DESTDIR="$pkgdir" sh install.sh
}
