"""Main window of the application."""

import time

from PyQt6 import uic
from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (QDialog, QHeaderView, QMainWindow,
                             QMessageBox, QTableWidgetItem)

from .. import pactl, pipewire
from ..config import CONFIG_FILE, load_devices_config, save_devices_config
from ..logging_utils import print_formatted
from . import form_path
from .add_device_dialog import AddDeviceDialog
from .filter_chain_dialog import FilterChainDialog


class DeviceOperation(QThread):
    """Runs a device operation off the UI thread; emits done((ok, message))
    on completion so the main thread can update the interface."""

    done = pyqtSignal(object)

    def __init__(self, work, parent=None):
        super().__init__(parent)
        self._work = work

    def run(self):
        try:
            result = self._work()
        except Exception as e:
            result = (False, f"Operation failed: {e}")
        self.done.emit(result)


class PipeWireManager(QMainWindow):
    """Lists the configured virtual devices and lets the user manage them."""

    def __init__(self):
        super().__init__()
        uic.loadUi(form_path("main_window.ui"), self)

        self.devices = load_devices_config()  # Loads the config
        self.last_sink_state = {}
        self._loaded_names = set()  # Sinks present in the graph, from the last refresh
        self._refresh_lock = False

        print_formatted(f"Loaded {len(self.devices)} devices from {CONFIG_FILE}.", "info")

        self.init_ui()

        # Automatically polls the refresh code
        # Only polls if there are modules actually loaded
        self.refresh_timer = QTimer(self)
        self.refresh_timer.timeout.connect(self.refresh_status)
        self.refresh_timer.timeout.connect(self._sync_rate_rules)
        self.refresh_timer.start(500)
        print_formatted("Polling timer started.", "debug")

        self.refresh_status()  # Refreshes the UI

        # Make sure the unit template and host script are current; running
        # hosts pick the changes up with a restart
        ok, unit_changed = pipewire.install_unit_template()
        if unit_changed:
            for name, info in self.devices.items():
                if info["sink_name"] in self._loaded_names:
                    pipewire.restart_device_service(info["sink_name"])

        # Release any sample rate forced by an older version's watchdog
        pipewire.clear_graph_rate()

        # Keep the sample-rate overrides in sync with the routing and toggles
        self._sync_rate_rules()

    # The generated WirePlumber rate rules: while a loaded device's combine
    # sink is the active output, its slaves are pinned to their common
    # sample rate via a generated override (WirePlumber restarts so its
    # nodes are re-created with the new audio.rate). Routing elsewhere
    # disables the override. The 500 ms refresh re-evaluates on every tick;
    # the host service covers the switches made while the app is closed.
    def _sync_rate_rules(self):
        # WirePlumber restarts take a few seconds to settle; don't
        # re-evaluate the routing during that window
        if time.monotonic() < getattr(self, "_wp_settle_until", 0):
            return
        if getattr(self, "_rate_worker", None) is not None:
            return  # a sync is already running
        default_sink = pipewire.get_default_sink()
        if not default_sink:
            return  # a restart or a query hiccup; try again next tick
        loaded = [(name, info) for name, info in self.devices.items()
                  if info["sink_name"] in pactl.get_available_sinks()]
        routed = next((name for name, info in loaded
                       if info["sink_name"] == default_sink and info.get("common_rate")), None)

        state = (default_sink, tuple((n, i.get("common_rate")) for n, i in loaded))
        if state == getattr(self, "_last_rate_state", None):
            return
        self._last_rate_state = state

        pending = [(info["sink_name"], name == routed)
                   for name, info in loaded if info.get("common_rate")]
        if not pending:
            return  # nothing to manage; the routing state is recorded

        # The restart and the re-assert take seconds; run them off the UI
        # thread so the window stays responsive
        def work():
            for sink_name, enabled in pending:
                if pipewire.set_wp_conf_enabled(sink_name, enabled,
                                                reassert_sink=default_sink):
                    self._wp_settle_until = time.monotonic() + 3
            return True, None

        self._rate_worker = DeviceOperation(work, self)
        self._rate_worker.done.connect(lambda *_: setattr(self, "_rate_worker", None))
        self._rate_worker.done.connect(self._rate_worker.deleteLater)
        self._rate_worker.start()

    def init_ui(self):
        """Wire up the widgets loaded from main_window.ui."""
        self.setWindowIcon(QIcon.fromTheme("audio-card"))

        # Add button; its icon and label come from main_window.ui
        self.add_btn.clicked.connect(self.add_device)

        # Row action buttons; their icons and labels come from main_window.ui
        # They act on the selected row (see update_action_buttons())
        self.load_btn.clicked.connect(self.load_or_unload_selected)
        self.edit_btn.clicked.connect(self.edit_selected)
        self.filters_btn.clicked.connect(self.edit_filters_selected)
        self.delete_btn.clicked.connect(self.delete_selected)
        self.table.itemSelectionChanged.connect(self.update_action_buttons)

        # Device Name and Description
        # Autoscaled by force_resize_layout()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)

        # Status
        # Fixed scaling (100)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(2, 100)

        self.update_action_buttons()

    # Selected device helpers
    # The action buttons in the button bar act on the selected row
    def _selected_device(self):
        """The name of the selected device, or None if nothing is selected."""
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        item = self.table.item(rows[0].row(), 0)
        return item.text() if item else None

    # Enables the action buttons only when a device is selected, and turns the
    # load button into an unload button for a device that is already loaded
    # (its icon, text and tooltip come from main_window.ui otherwise)
    def update_action_buttons(self):
        if self._active_operation is not None:
            return  # an operation is running; the buttons stay disabled
        name = self._selected_device()
        has_selection = name is not None
        loaded = has_selection and self.devices.get(name, {}).get("sink_name") in self._loaded_names

        if loaded:
            self.load_btn.setText("Unload")
            self.load_btn.setToolTip("Unload")
            self.load_btn.setIcon(QIcon.fromTheme("media-playback-stop"))
        else:
            self.load_btn.setText("Load")
            self.load_btn.setToolTip("Load")
            self.load_btn.setIcon(QIcon.fromTheme("media-playback-start"))
        self.load_btn.setEnabled(has_selection)
        self.edit_btn.setEnabled(has_selection)
        self.filters_btn.setEnabled(has_selection)
        self.delete_btn.setEnabled(has_selection)

    # Loads the selected device, or unloads it if it is already loaded
    def load_or_unload_selected(self):
        name = self._selected_device()
        if name is None:
            return
        if self.devices[name]["sink_name"] in self._loaded_names:
            self.unload_device(name)
        else:
            self.load_device(name)

    def edit_selected(self):
        name = self._selected_device()
        if name is not None:
            self.edit_device(name)

    def edit_filters_selected(self):
        name = self._selected_device()
        if name is not None:
            self.edit_filters(name)

    # Opens the filter chain window for the device; on accept the chains are
    # saved and the device is re-applied if it is loaded
    def edit_filters(self, device_name):
        print_formatted(f"Editing filter chains: {device_name}", "info")
        info = self.devices[device_name]
        dialog = FilterChainDialog(device_name, info, self)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            print_formatted("FilterChainDialog cancelled by user.", "debug")
            return

        info["filters"] = dialog.get_data()
        was_loaded = info["sink_name"] in pactl.get_available_sinks()

        if was_loaded:
            print_formatted(f"Re-applying device: {device_name}...", "info")

            def work():
                self._wp_settle_until = time.monotonic() + 15
                if not pipewire.apply_unload(info):
                    return False, "Could not re-apply the device after editing its filters."
                if not pipewire.apply_load(device_name, info):
                    return False, "Could not re-apply the device after editing its filters."
                self._sync_rate_rules()
                return True, None

            self._run_operation(work)

        print_formatted(f"Updated filter chains: {device_name}", "success")
        if self._save_config("Could not save the updated device to config."):
            print_formatted(f"Successfully saved device: {device_name}", "success")
        else:
            print_formatted(f"Failed to save device: {device_name}", "error")

    def delete_selected(self):
        name = self._selected_device()
        if name is not None:
            self.delete_device(name)

    # This cleanly stops the polling timer when the app is closed
    def closeEvent(self, event):
        if hasattr(self, 'refresh_timer'):
            self.refresh_timer.stop()
        super().closeEvent(event)

    # Initially triggers column scale handling
    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self.force_resize_layout)

    # Handles scaling for the table columns
    # First and second column are autoscaled with a 1:2 ratio
    # The status column is fixed at 100 and isn't handled by this
    def force_resize_layout(self):
        if not self.table.isVisible() or self.table.columnCount() < 3:
            return

        status_width = self.table.columnWidth(2)

        viewport_width = self.table.viewport().width()

        available_width = viewport_width - status_width

        if available_width <= 0:
            return

        part_width = available_width / 3.0

        w_name = int(part_width * 1)
        w_desc = int(part_width * 2)

        w_desc += (available_width - w_name - w_desc)

        self.table.setColumnWidth(0, w_name)
        self.table.setColumnWidth(1, w_desc)

    # Triggers the column scale handling when the window size changes
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.force_resize_layout()

    # Refresh handler
    # Runs every poll
    # Checks for changes and only repaints UI if changed
    # Stops polling if no modules are loaded
    # Way too complex, sorry
    def refresh_status(self):
        if self._refresh_lock:
            return
        self._refresh_lock = True

        try:
            if not self.devices:
                self._loaded_names = set()
                if self.table.rowCount() != 0:
                    print_formatted("No devices configured. Table is empty.", "info")
                    self.table.setRowCount(0)
                    self.last_sink_state = {}
                self.update_action_buttons()

                if self.refresh_timer.isActive():
                    print_formatted("No devices configured. Stopping polling timer.", "debug")
                    self.refresh_timer.stop()
                return

            sink_details = pactl.get_available_sinks()
            # A config drop-in the core has not picked up yet (PipeWire is
            # restarting, or down) still counts as loaded: it must stay
            # unloadable from here, even when pactl cannot see anything
            for dev_info in self.devices.values():
                dev_sink = dev_info["sink_name"]
                if (dev_sink not in sink_details
                        and dev_info.get("load_method") == "config"
                        and pipewire.conf_exists(dev_sink)):
                    sink_details[dev_sink] = {"state": "Pending"}
            self._loaded_names = set(sink_details)  # Used by update_action_buttons()

            current_state_snapshot = {}
            for sink_name, sink_info in sink_details.items():
                state = sink_info.get("state", "Unknown")
                volume = sink_info.get("volume", "N/A")
                mute = sink_info.get("mute", "no")

                current_state_snapshot[sink_name] = (state, volume, mute)

            has_changed = False

            if set(current_state_snapshot.keys()) != set(self.last_sink_state.keys()):
                has_changed = True
            else:
                for sink_name, data in current_state_snapshot.items():
                    if self.last_sink_state.get(sink_name) != data:
                        has_changed = True
                        break

            if not has_changed:
                print_formatted("No changes detected. Skipping UI update.", "DEBUG")
                return

            self.last_sink_state = current_state_snapshot

            device_count = len(self.devices)
            loaded_count = sum(1 for info in self.devices.values() if info["sink_name"] in sink_details)

            print_formatted(f"Found {loaded_count} out of {device_count} devices loaded.", "info")

            if loaded_count > 0 and not self.refresh_timer.isActive():
                print_formatted("Modules loaded. Resuming polling timer.", "debug")
                self.refresh_timer.start(500)
            elif loaded_count == 0 and self.refresh_timer.isActive():
                print_formatted("No modules loaded. Stopping polling timer.", "debug")
                self.refresh_timer.stop()

            self.table.setRowCount(device_count)

            for row, (name, info) in enumerate(self.devices.items()):
                sink_name = info["sink_name"]
                sink_info = sink_details.get(sink_name, {})
                pending = sink_info.get("state") == "Pending"
                loaded = sink_name in sink_details and not pending

                self.table.setItem(row, 0, QTableWidgetItem(name))
                self.table.setItem(row, 1, QTableWidgetItem(info["description"]))

                status_text = "Pending" if pending else ("Loaded" if loaded else "Unloaded")

                volume = sink_info.get("volume", "N/A")
                mute = sink_info.get("mute", "no")
                tooltip_text = f"Volume: {volume}\nMute: {'Yes' if mute == 'yes' else 'No'}"

                status_widget = QTableWidgetItem(status_text)
                status_widget.setToolTip(tooltip_text)

                state_val = sink_info.get('state', 'Unknown')
                if state_val == "RUNNING":
                    status_widget.setIcon(QIcon.fromTheme("media-playback-start"))
                elif state_val == "IDLE":
                    status_widget.setIcon(QIcon.fromTheme("media-playback-pause"))
                else:
                    status_widget.setIcon(QIcon.fromTheme("media-playback-stop"))

                status_widget.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

                if loaded:
                    status_widget.setForeground(Qt.GlobalColor.darkGreen)
                elif pending:
                    status_widget.setForeground(Qt.GlobalColor.darkYellow)
                    status_widget.setToolTip(
                        "Declared in a PipeWire drop-in; it will be available "
                        "once PipeWire (re)starts")
                else:
                    status_widget.setForeground(Qt.GlobalColor.darkRed)

                self.table.setItem(row, 2, status_widget)

            print_formatted(f"Table updated with {device_count} rows.", "debug")
            self.update_action_buttons()

        finally:
            self._refresh_lock = False

    # Saves the config and repaints the table, showing an error box on failure
    def _save_config(self, failure_message):
        if not save_devices_config(self.devices):
            QMessageBox.critical(self, "Save Failed", failure_message)
            return False

        self.last_sink_state = {}  # Forces a UI update and refreshes
        self.refresh_status()
        return True

    # Opens device creation dialog to create new device
    def add_device(self):
        print_formatted("User clicked 'Add Device' button.", "info")
        dialog = AddDeviceDialog(self)

        print_formatted("Showing AddDeviceDialog...", "debug")
        if dialog.exec() != QDialog.DialogCode.Accepted:
            print_formatted("AddDeviceDialog cancelled by user.", "debug")
            return

        print_formatted("AddDeviceDialog accepted.", "info")
        data = dialog.get_data()

        if data["name"] in self.devices:
            print_formatted(f"Duplicate device name: '{data['name']}' already exists.", "warning")
            QMessageBox.warning(self, "Duplicate", f"A device named '{data['name']}' already exists.")
            return

        self.devices[data["name"]] = {
            "sink_name": data["sink_name"],
            "description": data["description"],
            "slaves": data["slaves"],
            "latency_compensate": data["latency_compensate"],
            "extra_args": data["extra_args"],
            "load_method": data["load_method"],
            "common_rate": data["common_rate"]
        }

        print_formatted(f"Added device '{data['name']}' to internal list.", "info")

        print_formatted("Saving updated config to devices.json...", "debug")
        if self._save_config("Could not save the new device to config."):
            print_formatted(f"Successfully saved device: {data['name']}", "success")
        else:
            print_formatted(f"Failed to save device: {data['name']}", "error")

    # Opens device creation dialog to edit existing device
    def edit_device(self, device_name):
        print_formatted(f"Editing device: {device_name}", "info")
        info = self.devices[device_name]
        was_loaded = info["sink_name"] in pactl.get_available_sinks()

        dialog = AddDeviceDialog(self)
        dialog.name_input.setText(device_name)
        dialog.sink_input.setText(info["sink_name"])
        dialog.desc_input.setText(info["description"])
        dialog.latency_check.setChecked(bool(info.get("latency_compensate")))
        dialog.extra_args_input.setText(info.get("extra_args", ""))
        dialog.load_method_combo.setCurrentIndex(1 if info.get("load_method") == "config" else 0)
        dialog.common_rate_check.setChecked(bool(info.get("common_rate")))

        for i in range(dialog.sinks_list.count()):
            item = dialog.sinks_list.item(i)
            if item.data(Qt.ItemDataRole.UserRole) in info["slaves"]:
                item.setCheckState(Qt.CheckState.Checked)

        print_formatted("Showing AddDeviceDialog...", "debug")
        if dialog.exec() != QDialog.DialogCode.Accepted:
            print_formatted("AddDeviceDialog cancelled by user.", "debug")
            return

        print_formatted("AddDeviceDialog accepted.", "info")
        data = dialog.get_data()

        # The device being edited is allowed to keep its own name
        if data["name"] in self.devices and data["name"] != device_name:
            print_formatted(f"Duplicate device name: '{data['name']}' already exists.", "warning")
            QMessageBox.warning(self, "Duplicate", f"A device named '{data['name']}' already exists.")
            return

        self.devices[data["name"]] = {
            "sink_name": data["sink_name"],
            "description": data["description"],
            "slaves": data["slaves"],
            "latency_compensate": data["latency_compensate"],
            "extra_args": data["extra_args"],
            "load_method": data["load_method"],
            "common_rate": data["common_rate"],
            # The configured filter chains survive an edit, pruned to the
            # slaves that are still part of the device
            "filters": [entry for entry in info.get("filters", [])
                        if entry.get("slave") in data["slaves"]],
        }

        if device_name != data["name"]:
            del self.devices[device_name]

        # Re-applies the device with the edited settings (unloading with the
        # old load method first, in case it changed)
        if was_loaded:
            print_formatted(f"Re-applying device: {data['name']}...", "info")
            old_info = info
            new_info = self.devices[data["name"]]

            def work():
                self._wp_settle_until = time.monotonic() + 15
                pipewire.apply_unload(old_info)
                if not pipewire.apply_load(data["name"], new_info):
                    return False, "Could not re-apply the device after editing."
                self._sync_rate_rules()
                return True, None

            self._run_operation(work)

        print_formatted(f"Updated device: {data['name']}", "success")
        print_formatted("Saving updated config to devices.json...", "debug")
        if self._save_config("Could not save the updated device to config."):
            print_formatted(f"Successfully saved device: {data['name']}", "success")
        else:
            print_formatted(f"Failed to save device: {data['name']}", "error")

    # Opens delete confirmation prompt, if yes deletes and unloads device
    def delete_device(self, device_name):
        print_formatted(f"Deleting device: {device_name}", "warning")

        if device_name not in self.devices:
            print_formatted(f"Device '{device_name}' no longer exists.", "warning")
            QMessageBox.warning(self, "Not Found", f"Device '{device_name}' was not found.")
            return

        info = self.devices[device_name]

        reply = QMessageBox.question(
            self,
            "Delete Device",
            f"Are you sure you want to delete '{device_name}'?\nThis will also unload it if it's loaded.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )

        if reply == QMessageBox.StandardButton.No:
            print_formatted("Deletion cancelled by user.", "debug")
            return

        # Unloads the device before deleting so no declaration is left behind
        def work():
            self._wp_settle_until = time.monotonic() + 15
            if info["sink_name"] in pactl.get_available_sinks():
                if not pipewire.apply_unload(info):
                    return False, "Could not unload the device before deletion."
            pipewire.remove_device_state(info["sink_name"])
            # The device is gone for good; stop and disable its host service
            # so no enabled instance is left behind at boot
            pipewire.service_stop(info["sink_name"])
            pipewire.disable_wp_conf(info["sink_name"])
            return True, None

        def on_done(device_name, ok, message):
            if ok:
                print_formatted(f"Deleted device: {device_name}", "success")
                del self.devices[device_name]
            else:
                QMessageBox.warning(self, "Delete Failed", message)
            print_formatted("Saving updated config to devices.json...", "debug")
            if self._save_config("Could not save the config after deletion."):
                print_formatted("Successfully saved config after deletion.", "success")
            else:
                print_formatted("Failed to save config after deletion.", "error")

        self._run_operation(work, lambda result: on_done(device_name, *result))

    _active_operation = None

    # Runs a device operation in a worker thread; the UI stays responsive and
    # the completion handler updates the interface on the main thread.
    def _run_operation(self, work, on_done=None):
        self._set_actions_enabled(False)
        worker = DeviceOperation(work, self)
        worker.done.connect(self._operation_done)
        if on_done is not None:
            worker.done.connect(on_done)
        worker.done.connect(worker.deleteLater)
        self._active_operation = worker
        worker.start()

    def _set_actions_enabled(self, enabled):
        for btn in (self.add_btn, self.load_btn, self.edit_btn, self.filters_btn, self.delete_btn):
            btn.setEnabled(enabled)

    def _operation_done(self, result):
        self._active_operation = None
        self._set_actions_enabled(True)
        self.refresh_status()

    # Device loader / unloader
    # Devices are declared either as modules hosted by a systemd user service
    # (default -- no PipeWire restarts, clients like players keep running) or
    # as config drop-ins (requires a PipeWire restart). See pipewire.load_method().
    # The operations run in a worker thread; the completion handlers update the
    # interface on the main thread.
    def load_device(self, device_name):
        info = self.devices[device_name]
        sink_name = info["sink_name"]

        print_formatted(f"Attempting to load device: {device_name} (sink_name={sink_name})", "info")
        if sink_name in pactl.get_available_sinks():
            print_formatted(f"{device_name} is already loaded.", "warning")
            self.refresh_status()
            return

        def work():
            self._wp_settle_until = time.monotonic() + 15
            if not pipewire.apply_load(device_name, info):
                return False, f"The sink '{sink_name}' did not appear. Check the logs for details."
            self._sync_rate_rules()
            return True, None

        self._run_operation(work, lambda result: self._load_done(device_name, *result))

    def _load_done(self, device_name, ok, message):
        if ok:
            print_formatted(f"Loaded {device_name} successfully", "success")
        else:
            QMessageBox.warning(self, "Load Failed", message)
        self.refresh_status()

    def unload_device(self, device_name):
        info = self.devices[device_name]
        sink_name = info["sink_name"]

        print_formatted(f"Attempting to unload device: {device_name} (sink_name={sink_name})", "info")
        # A config drop-in can be unloaded even when the sink is not
        # visible (PipeWire down or mid-restart) — removing the file is
        # what unload means for that backend
        if sink_name not in pactl.get_available_sinks() \
                and not pipewire.conf_exists(sink_name):
            print_formatted(f"{device_name} is not loaded.", "warning")
            self.refresh_status()
            return

        def work():
            self._wp_settle_until = time.monotonic() + 15
            if not pipewire.apply_unload(info):
                return False, "Could not unload the device. Check the logs for details."
            self._sync_rate_rules()
            return True, None

        self._run_operation(work, lambda result: self._unload_done(device_name, *result))

    def _unload_done(self, device_name, ok, message):
        if ok:
            print_formatted(f"Unloaded {device_name} successfully", "success")
        else:
            QMessageBox.warning(self, "Unload Failed", message)
        self.refresh_status()
