# Release packages

## Arch Linux

1. Set the version in `pvdm/version.py` (`relVersion = "X.Y.Z"`,
   `isRelease = True`) and commit.
2. Tag and push:

   ```sh
   git tag vX.Y.Z && git push origin main --tags
   ```

3. Build from the tagged archive:

   ```sh
   mkdir release && cd release
   cp ../packaging/PKGBUILD-release PKGBUILD
   sed -i 's/^pkgver=.*/pkgver=X.Y.Z/' PKGBUILD
   updpkgsums
   makepkg -s
   ```

4. Attach the resulting `pipewire-virtual-device-manager-X.Y.Z-1-any.pkg.tar.zst`
   to the GitHub release. GitHub generates the source archive for the tag
   automatically.
