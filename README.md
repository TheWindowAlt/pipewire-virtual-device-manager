# PipeWire Virtual Device Manager

A small Qt (PyQt6) front-end for managing PipeWire/PulseAudio virtual output devices
(`module-combine-sink`), so you can create, load, unload, edit and delete combined
sinks without touching `pactl` by hand.

## Requirements

- Python 3
- [PyQt6](https://pypi.org/project/PyQt6/)
- PipeWire with `pactl` (its PulseAudio compatibility layer) and
  WirePlumber
- liblilv (optional — only needed to list LV2 filter plugins and their
  native UIs)
- Qt Widgets Designer (optional, only needed to edit the UI)

## Running

```sh
./pipewire-virtual-device-manager.py
```

Command-line options:

| Option | Meaning |
| --- | --- |
| `-d`, `--debug` | Show basic debugging information. |
| `-D`, `--DEBUG` | Show advanced debugging information (implies `-d`). |

## Installing

The KDevelop project (Custom Build System) has an **Install** build
configuration that runs `install.sh` through pkexec. It installs the
application to `/usr/local/lib/pipewire-virtual-device-manager`, creates a
`pipewire-virtual-device-manager` symlink in `/usr/local/bin`, and adds an
application shortcut to `/usr/local/share/applications`:

```sh
sudo ./install.sh          # or: Project → Install in KDevelop
pipewire-virtual-device-manager
```

`PVDM_PREFIX` overrides the installation prefix (defaults to `/usr/local`).
`DESTDIR` stages the install into a package build root instead (see the
shipped `PKGBUILD` for an Arch/AUR-style build).

## Filter chains

The **Filters** button opens a separate window where each device's outputs can
get their own serial chain of filter plugins (a wrapper sink is created per
filtered device, and the combine targets the wrappers):

- **Builtin filters** come with prewritten parameter editors (the biquads,
  volume, delay, convolver).
- **LADSPA** plugins are discovered by scanning the plugin directories;
  the editors are generated from each plugin's own control-port metadata.
  Files with nonstandard descriptor layouts (e.g. LSP's LADSPA build) are
  detected and skipped rather than misparsed.
- **LV2** plugins are enumerated through liblilv with full parameter metadata
  and native UI detection.

For LV2 plugins that provide one, the **Native UI** button opens the plugin's
own UI window (LSP, Calf, ...). Every control changed there updates the chain
in real time. The native UI runs in a separate, lowest-priority process that
self-terminates if the plugin's rendering misbehaves, so it can not take the
application or the desktop down.

## Project layout

```
pipewire-virtual-device-manager.py   Launcher (just calls pvdm.app.main)
pvdm/
├── app.py                 Command-line parsing + QApplication setup
├── config.py              devices.json loading/saving
├── logging_utils.py       Coloured terminal logging (print_formatted)
├── pactl.py               pactl sink listing/parsing (device states, volumes)
├── pipewire.py            Writes the PipeWire config drop-ins that declare
│                          virtual devices, and restarts the services
├── version.py             relVersion / isRelease
└── ui/
    ├── __init__.py        form_path() helper
    ├── main_window.py     PipeWireManager (device table + actions)
    ├── add_device_dialog.py
    └── forms/             Qt Widgets Designer .ui files
        ├── main_window.ui
        └── add_device_dialog.ui
```

## Editing the UI in Qt Widgets Designer

The `.ui` files in `pvdm/ui/forms/` are the single source of truth for the
interface — there is no `pyuic6` build step. Each dialog loads its form with
`uic.loadUi()` when it is constructed, so changes saved in Designer show up the
next time the window/dialog opens (restart the app for the main window).

Open a form directly:

```sh
designer pvdm/ui/forms/main_window.ui
```

or use *File → Open* in Designer and pick a form from `pvdm/ui/forms/`.

### Icons

Set icons on the form itself: select a widget, open its `icon` property and
pick from the **Theme** tab of the icon chooser (or point it at a file).
Designer stores theme picks as `<iconset theme="list-add"/>`, which `uic`
loads via `QIcon.fromTheme()`, so they keep following the desktop icon theme.
Icons and labels live entirely in the forms — set them in Designer and the
Python code never touches them.

The window icons are still set from Python (`setWindowIcon(...)` in each
window class), which overrides any `windowIcon` you set in the form.

### Row actions

The device table is single-selection by row, and the Load / Unload / Edit /
Delete buttons in the button bar act on the selected row. They are disabled
until a row is selected. The load button is a single toggle: the form defines
its resting Load appearance, and `update_action_buttons()` swaps its icon,
text and tooltip to Unload when the selected device's module is loaded, using
the module list cached by the last `refresh_status()` poll (up to 500 ms
stale). Clicking it loads or unloads accordingly.

### Margins

The main window's `main_layout` sets its margins explicitly (9 px) instead of
leaving them at "default". This is deliberate: PyQt's
`uic.loadUi(path, self)` has a quirk — when loading into a `QMainWindow`
*subclass*, its `topIsLayoutWidget()` check matches by exact type, fails to
recognise the subclass, and forces the top-level layout's default margins to
0. That is why the window used to render flush to the edges. Explicit margins
in the form make Designer's preview and the running app agree, and are
unaffected by the quirk. Change them freely in Designer (select `main_layout`
in the object inspector and edit `leftMargin`/`topMargin`/`rightMargin`/
`bottomMargin`).

### What Designer can't show

- **Spacers.** Designer draws them as a dashed/hatched "spring" texture; at
runtime they are invisible layout glue.
- **Table contents.** Rows are created by `refresh_status()`, so the table is
empty in Designer.

### Widget names the Python code relies on

Renaming these objects in Designer will break the corresponding Python code, so
update `pvdm/ui/*.py` at the same time if you rename them.

| Form | Object names |
| --- | --- |
| `main_window.ui` | `add_btn`, `load_btn`, `edit_btn`, `delete_btn`, `table` |
| `add_device_dialog.ui` | `name_input`, `sink_input`, `desc_input`, `sinks_list`, `latency_check`, `extra_args_input`, `button_box` |

A few presentation details stay in Python because Designer can't express them:
the window icons and the per-column resize modes/widths of the device table.

## How devices are created

Virtual devices use PipeWire's native `libpipewire-module-combine-stream`
engine. Two load methods are available, selectable per device in the edit
dialog (stored as `load_method` in devices.json):

**Service (default)** — the module is hosted by a long-lived systemd user
service (`pvdm-device@*.service`) that feeds it to PipeWire as a client.
Loading/unloading only starts/stops that service: **the PipeWire core never
restarts**, so players keep running (no restarting Qmmp after every change).
The sink also comes back at boot without the app running. If the host
process dies, systemd restarts it.

**Config file + service restart** — the device is declared in a drop-in file
(`60-pvdm-*.conf`) in `~/.config/pipewire/pipewire.conf.d/`, owned by the
PipeWire core itself. Applying changes restarts the PipeWire services, which
momentarily interrupts all audio (and clients that do not reconnect, like
Qmmp's PipeWire output, must be restarted). Useful if you prefer the sink to
be owned by the core. Requires the config directory to be writable — if it is
root-owned, the app falls back to elevated writes (sudo/pkexec).

In both cases the slaves are matched by rule (`node.name`), so a device that
reconnects (replug, suspend/resume) reattaches automatically. Every module
the app declares is `nofail`: a device this app generates can never take the
PipeWire core down with it — at worst its own sink is missing.

## Configuration

Devices are stored in `devices.json` inside the user's configuration
directory:

```
~/.config/pipewire-virtual-device-manager/devices.json
```

(`XDG_CONFIG_HOME` is honoured.) An empty list is created automatically on
first run, and a `devices.json` left in the working or home directory by an
older version is migrated to the new location on first launch:

```json
[
  {
    "name": "My Device",
    "sink_name": "my_device",
    "description": "What the device is for",
    "slaves": ["alsa_output.pci-0000_00_1f.3.analog-stereo"],
    "latency_compensate": true,
    "extra_args": ""
  }
]
```

Optional keys (written only when set):

- `latency_compensate` — enables the module's latency correction (delay
buffers keep slower devices in sync with the fastest one). Written as
`combine.latency-compensate` in the drop-in.
- `extra_args` — additional module arguments, written as-is into the
module's `args` block, one per line, in spa JSON `key = value` form (for
example `audio.rate = 48000`). Reserved keys (`combine.mode`, `node.name`,
`node.description`, `combine.latency-compensate`, `stream.rules`,
`stream.props`, `combine.props`) are dropped with a warning.

Note: `adjust_time`, which appears in PulseAudio guides, is **silently
ignored** by PipeWire's combine-sink implementation — there is no
rate-adjustment timer to tune. PipeWire's equivalent automatic correction is
`latency_compensate`.

## License

MIT — see [LICENSE](LICENSE).
