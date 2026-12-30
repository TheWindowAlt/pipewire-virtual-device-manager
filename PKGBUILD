# PKGBUILD for PipeWire Virtual Device Manager.
#
# Builds a package from the source tree it sits in — a git checkout or an
# extracted release tarball — with no network access. Run it wherever the
# tree is:
#     makepkg -si
#
# The version is derived from git when available (a vX.Y.Z tag, else
# r<commit count>.<short hash>), and from pvdm/version.py otherwise.
# For a strictly checksummed release build from a tag archive, use
# packaging/PKGBUILD-release instead.

pkgname=pipewire-virtual-device-manager
pkgver=r19.274e43f
pkgrel=1
pkgdesc="A basic PySide6 app for managing virtual PipeWire audio sinks, used to play audio on multiple devices at once."
arch=('any')
url="https://github.com/TheWindowAlt/pipewire-virtual-device-manager"
license=('MIT')
depends=(
    'python'
    'python-pyside6'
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

pkgver() {
    cd "$startdir"
    if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        # vX.Y.Z tags become 0.6.0, vX.Y.Z-3-gabcd123 becomes 0.6.0.r3.abcd123;
        # without tags the commit count and short hash are used. The pipe to
        # sed would swallow git's exit status, so the tag check is explicit
        if git describe --tags --long >/dev/null 2>&1; then
            git describe --tags --long | sed 's/^v//;s/\([^-]*-g\)/r\1/;s/-/./g'
        else
            printf "r%s.%s" "$(git rev-list --count HEAD)" \
                "$(git rev-parse --short HEAD)"
        fi
    else
        # No git: take the version from the source, dropping the "-Source"
        # suffix development trees carry
        sed -n 's/^relVersion *= *"\([^"]*\)".*/\1/p' pvdm/version.py \
            | sed 's/-Source$//'
    fi
}

package() {
    cd "$startdir"
    PVDM_PREFIX=/usr DESTDIR="$pkgdir" sh install.sh
}
