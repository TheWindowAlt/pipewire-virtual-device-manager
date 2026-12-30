# PipeWire Virtual Device Manager

A small PyQt6 front-end for PipeWire that manages combine sinks: group
several output devices (say, headphones + a soundbar) into one virtual
output — no `pactl` by hand.

## Requirements

- Python 3 and [PyQt6](https://pypi.org/project/PyQt6/)
- PipeWire (with `pactl`) and WirePlumber
- liblilv (optional — LV2 filter listing and native plugin UIs)
- Qt Widgets Designer (optional — only for editing the UI)

## Running

```sh
./pipewire-virtual-device-manager.py
```

`-d`/`--debug` prints debug logging; `-D`/`--DEBUG` also prints advanced
debug output.

## Installing

### Release

Release packages are available for some Linux distributions, and can also be installed using the universal method with the source zip.

#### Universal

#### Arch Linux



### Source

#### Universal

```sh
sudo ./install.sh
```

Installs to `/usr` by default. (`PVDM_PREFIX` overrides it)
Also adds an application shortcut.
`sudo ./install.sh uninstall` removes it again.

#### Arch Linux

On Arch-based systems, build a package from the included `PKGBUILD` — it
pulls the latest commit straight from the git repository:

```sh
mkdir build && cp PKGBUILD build/ && cd build
makepkg -si
```

For tagged releases there is a release PKGBUILD in
`packaging/PKGBUILD-release` — it builds the fixed version from the
tagged GitHub archive instead of git HEAD (`updpkgsums` fills in its
checksum once the tag exists): `makepkg -s` then produces an installable
`pipewire-virtual-device-manager-<version>-1-any.pkg.tar.zst` for the
release.

The `PKGBUILD` always fetches from git; to package a tarball instead, point
its `source=()` at the tarball file. Generating one:

```sh
git archive --prefix="pipewire-virtual-device-manager-0.6.0/" \
            --format=tar.gz \
            -o pipewire-virtual-device-manager-0.6.0.tar.gz HEAD
```

Installing from a tarball needs no git on the target machine:

```sh
tar xzf pipewire-virtual-device-manager-0.6.0.tar.gz
cd pipewire-virtual-device-manager-0.6.0
sudo ./install.sh
```

That produces the exact same `/usr` tree as the package.

## How devices are created

Virtual devices use PipeWire's `libpipewire-module-combine-stream` engine.
Two load methods are available, selectable per device in the edit dialog:

- **Service (default)** — the module is hosted by a systemd user service.
  Loading/unloading only starts/stops that service: the PipeWire core never
  restarts, so players keep running, and the sink comes back at boot without
  the app.
- **Config drop-in** — the device is declared in a `60-pvdm-*.conf` file in
  `~/.config/pipewire/pipewire.conf.d/`, owned by the PipeWire core. Every
  change restarts the audio services. If the config directory is root-owned,
  the app falls back to elevated writes (sudo/pkexec).

Slaves are matched by rule (`node.name`), so a device that reconnects
(replug, suspend/resume) reattaches automatically. Every module the app
declares is `nofail`: a broken device can never take the PipeWire core down
with it — at worst its own sink is missing, and a device whose drop-in has
not been picked up yet shows as *Pending* and stays unloadable from the app.

## Filter chains

> [!IMPORTANT]
> This is an advanced feature.

The **Filters** button opens a window where each output of a device can get
its own chain of filter plugins (a wrapper sink is created per filtered
output, and the combine targets the wrappers):

- **Builtin filters** (biquads, volume, delay, convolver, etc.) come with
  prewritten parameter editors.
- **LADSPA** plugins are discovered by scanning the plugin directories;
  editors are generated from each plugin's control-port metadata.
- **LV2** plugins are enumerated through liblilv with full parameter
  metadata.

For LV2 plugins that provide one, the **Native UI** button opens the
plugin's own UI window and streams changes back live. It runs in a separate,
lowest-priority process that self-terminates if the plugin misbehaves, so it
can not take the application or the desktop down.

> [!WARNING]
> Native UI support is experimental.

## Configuration

Devices are stored in `devices.json` in the user's configuration directory
(`~/.config/pipewire-virtual-device-manager/`, honouring `XDG_CONFIG_HOME`),
created empty on first run. A `devices.json` left in the working or home
directory by an older version is migrated automatically.

Optional per-device keys:

- `latency_compensate` — delay buffers keep slower slaves in sync.
- `extra_args` — raw module arguments, one spa JSON `key = value` per line;
  keys the app builds itself are dropped with a warning.
- `load_method` — `service` (default) or `config`.
- `common_rate` — pin the graph and devices to a common sample rate while the device is
  in use. Causes WirePlumber restart when switching to and from device.

## Development

The `.ui` files in `pvdm/ui/forms/` are the single source of truth for the
interface — edit them with Qt Widgets Designer; there is no `pyuic` build
step, forms load at runtime with `uic.loadUi()`. An offscreen smoke test
covers the UI, config handling and the generated drop-ins:

```sh
python3 tests/smoke_offscreen.py
```

## License

MIT — see [LICENSE](LICENSE).
