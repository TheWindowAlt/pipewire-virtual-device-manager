# Release packages

## Arch Linux

1. Set the version in `packaging/PKGBUILD-release` (`pkgver = "X.Y.Z"`)
   and commit — the version lives in the tag and the PKGBUILD, the app
   itself carries none.
2. Tag and push:

   ```sh
   git tag vX.Y.Z && git push origin main --tags
   ```

3. Build from the tagged archive:

   ```sh
   mkdir release && cd release
   cp ../packaging/PKGBUILD-release PKGBUILD
   updpkgsums
   makepkg -s
   ```

4. Attach the resulting `pipewire-virtual-device-manager-X.Y.Z-1-any.pkg.tar.zst`
   to the GitHub release. GitHub generates the source archive for the tag
   automatically.
