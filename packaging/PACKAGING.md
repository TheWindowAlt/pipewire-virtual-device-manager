# Release packages

## Creating a release package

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

## Installing a release package

```sh
sudo pacman -U pipewire-virtual-device-manager-0.6.0-1-any.pkg.tar.zst
```
