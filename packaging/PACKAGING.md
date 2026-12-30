# Release packages

## Arch Linux

1. Set the version in `packaging/PKGBUILD-release` (`pkgver = "X.Y.Z"`)
   and commit — the version lives in the tag and the PKGBUILD, the app
   itself carries none.
2. Tag and push:

   ```sh
   git tag X.Y.Z && git push origin main --tags
   ```

3. Build a package from the local tree at the tag — the release PKGBUILD
   uses no network, so make sure the tree is the one you tagged:

   ```sh
   git checkout X.Y.Z          # or: extract the tag archive
   cp packaging/PKGBUILD-release PKGBUILD
   makepkg -s
   git checkout main
   ```

4. Attach the resulting `pipewire-virtual-device-manager-X.Y.Z-1-any.pkg.tar.zst`
   to the GitHub release. GitHub generates the source archive for the tag
   automatically.
