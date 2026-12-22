# Maintainer: Raphael <raphael.girard.iut@gmail.com>
pkgname=something-x
pkgver=1.10.0
pkgrel=1
pkgdesc="GTK4 companion app for Nothing and CMF Bluetooth devices, including Headphone (1)"
arch=('any')
url="https://github.com/Neotech3000/something-x"
license=('MIT')
depends=('python' 'python-gobject' 'python-cairo' 'python-dbus' 'gtk4' 'libadwaita' 'bluez')
makedepends=('python-build' 'python-installer' 'python-wheel' 'python-setuptools' 'python-setuptools-scm')
optdepends=('libpulse: volume control via pactl' 'libnotify: desktop notifications')
source=("https://files.pythonhosted.org/packages/source/s/something-x/something_x-${pkgver}.tar.gz")
sha256sums=('SKIP')

prepare() {
    cd "something_x-${pkgver}"
    sed -i 's/, "setuptools-scm>=8"//' pyproject.toml
}

build() {
    cd "something_x-${pkgver}"
    python -m build --wheel --no-isolation
}

package() {
    cd "something_x-${pkgver}"
    python -m installer --destdir="$pkgdir" dist/*.whl
    install -Dm644 LICENSE "${pkgdir}/usr/share/licenses/${pkgname}/LICENSE"
    install -Dm644 nothing_app/data/com.something.x.omarchy.desktop \
        "${pkgdir}/usr/share/applications/com.something.x.omarchy.desktop"
}
