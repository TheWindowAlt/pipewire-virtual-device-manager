# Release packages

## Arch Linux

1. Set the version in `packaging/PKGBUILD-release` (`pkgver = "X.Y.Z"`)
   and commit.
2. Tag and push:

   ```sh
   git tag X.Y.Z && git push origin main --tags
   ```

3. Build a package from the local tree at the tag:

   ```sh
   git checkout X.Y.Z
   cp packaging/PKGBUILD-release PKGBUILD
   makepkg -s
   git checkout -- PKGBUILD    # restore the repo's own PKGBUILD,
   git checkout main           # or the switch back is refused
   ```

4. Attach the resulting `pipewire-virtual-device-manager-X.Y.Z-1-any.pkg.tar.zst`
   to the GitHub release. GitHub generates the source archive for the tag
   automatically.
