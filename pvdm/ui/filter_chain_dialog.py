"""Dialogs for configuring per-device filter chains."""

import json
import sys
from pathlib import Path

from PyQt6 import uic
from PyQt6.QtCore import Qt, QProcess, QTimer
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (QApplication, QCheckBox, QDialog, QHBoxLayout,
                             QDoubleSpinBox, QFileDialog, QFormLayout, QLineEdit,
                             QMessageBox, QPlainTextEdit, QPushButton, QSpinBox,
                             QWidget)

from .. import filters, pactl
from ..logging_utils import print_formatted
from . import form_path


class FilterPickerDialog(QDialog):
    """Lets the user pick a filter plugin from the catalog."""

    def __init__(self, parent=None):
        super().__init__(parent)
        uic.loadUi(form_path("filter_picker_dialog.ui"), self)

        self.setWindowIcon(QIcon.fromTheme("audio-card"))
        self.entries = filters.catalog()
        self._selected = None

        if not filters.lv2_available():
            self.status_label.setText("LV2 plugins need liblilv to be listed.")

        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        self.search_input.textChanged.connect(self.populate)
        self.plugins_list.itemDoubleClicked.connect(lambda *_: self.accept())
        self.populate()

    def populate(self):
        search = (self.search_input.text() or "").lower()
        self.plugins_list.clear()
        for entry in self.entries:
            text = f"{filters.entry_group(entry)}: {entry['name']}"
            if search and search not in text.lower():
                continue
            self.plugins_list.addItem(text)
            self.plugins_list.item(self.plugins_list.count() - 1).setData(
                Qt.ItemDataRole.UserRole, entry)

    def get_entry(self):
        item = self.plugins_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None


class FilterChainDialog(QDialog):
    """Edits the per-device filter chains of one virtual device.

    The left list shows the device's slaves; each slave has its own serial
    chain of filter nodes, edited with the buttons and the parameter form.
    """

    def __init__(self, device_name, info, parent=None):
        super().__init__(parent)
        uic.loadUi(form_path("filter_chain_dialog.ui"), self)

        self.setWindowIcon(QIcon.fromTheme("audio-card"))
        self.device_name = device_name
        self.info = info

        # {slave: [node, ...]} in device order, deep-copied from the config
        self.chains = {}
        for entry in info.get("filters") or []:
            slave = entry.get("slave")
            nodes = entry.get("nodes") or []
            if slave in info["slaves"] and nodes:
                self.chains[slave] = [dict(node) for node in nodes]

        # Sink descriptions for readable slave labels (several sinks can
        # end in the same ".analog-stereo" tail, which is ambiguous)
        self._sink_descriptions = {
            sink_name: sink.get("description")
            for sink_name, sink in pactl.get_available_sinks().items()
        }

        self.device_label.setText(f"Filter chains for '{device_name}'")
        self.params_form = self.params_contents.layout()
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        self.add_btn.clicked.connect(self.add_node)
        self.remove_btn.clicked.connect(self.remove_node)
        self.native_ui_btn.clicked.connect(self.open_native_ui)
        self.up_btn.clicked.connect(lambda: self.move_node(-1))
        self.down_btn.clicked.connect(lambda: self.move_node(1))
        self.slaves_list.currentRowChanged.connect(lambda _row: self.load_slave())
        self.nodes_list.currentRowChanged.connect(lambda _row: self.render_params())

        # The native UI helper process and its plumbing
        self._native_process = None
        self._native_node = None
        self._native_stderr = []  # tail of the helper's stderr, for reports
        self._native_symbols = {}
        self._param_widgets = {}  # param name → editor widget, for in-place updates
        self._native_refresh = QTimer(self)
        self._native_refresh.setSingleShot(True)
        self._native_refresh.setInterval(200)
        self._native_refresh.timeout.connect(self._refresh_native_node)

        for slave in info["slaves"]:
            self.slaves_list.addItem(self._slave_label(slave))
            self.slaves_list.item(self.slaves_list.count() - 1).setToolTip(slave)
        if self.slaves_list.count():
            self.slaves_list.setCurrentRow(0)

        print_formatted(f"FilterChainDialog opened for {device_name}.", "debug")

    # --- helpers -----------------------------------------------------

    def _slave_label(self, slave):
        marker = "  ●" if self.chains.get(slave) else ""
        return f"{self._slave_display(slave)}{marker}"

    def _slave_display(self, slave):
        """The sink's description when known, else its name tail."""
        return self._sink_descriptions.get(slave) or (
            slave.rsplit(".", 1)[-1] if "." in slave else slave)

    def _slave_at(self, row):
        if 0 <= row < len(self.info["slaves"]):
            return self.info["slaves"][row]
        return None

    def _current_slave(self):
        return self._slave_at(self.slaves_list.currentRow())

    def _current_nodes(self):
        slave = self._current_slave()
        if slave is None:
            return []
        return self.chains.setdefault(slave, [])

    def _current_node(self):
        nodes = self._current_nodes()
        row = self.nodes_list.currentRow()
        if 0 <= row < len(nodes):
            return nodes[row]
        return None

    def _node_label(self, node):
        return filters.node_summary(node)

    def _mark_slave_row(self, row):
        slave = self._slave_at(row)
        if slave is not None:
            self.slaves_list.item(row).setText(self._slave_label(slave))

    # --- chain editing ------------------------------------------------

    def load_slave(self):
        self.nodes_list.clear()
        for node in self._current_nodes():
            self.nodes_list.addItem(self._node_label(node))
        if self.nodes_list.count():
            self.nodes_list.setCurrentRow(0)
        self.render_params()

    def _refresh_current_node_label(self):
        row = self.nodes_list.currentRow()
        if 0 <= row < self.nodes_list.count():
            self.nodes_list.item(row).setText(self._node_label(self._current_node()))
            self._mark_slave_row(self.slaves_list.currentRow())

    def add_node(self):
        picker = FilterPickerDialog(self)
        if picker.exec() != QDialog.DialogCode.Accepted:
            return
        entry = picker.get_entry()
        if entry is None:
            return
        node = filters.node_from_entry(entry)
        self._current_nodes().append(node)
        self.nodes_list.addItem(self._node_label(node))
        self.nodes_list.setCurrentRow(self.nodes_list.count() - 1)
        self._mark_slave_row(self.slaves_list.currentRow())
        print_formatted(f"Added filter node: {self._node_label(node)}", "debug")

    def remove_node(self):
        row = self.nodes_list.currentRow()
        nodes = self._current_nodes()
        if not 0 <= row < len(nodes):
            return
        del nodes[row]
        self.load_slave()

    def move_node(self, delta):
        row = self.nodes_list.currentRow()
        nodes = self._current_nodes()
        target = row + delta
        if not (0 <= row < len(nodes) and 0 <= target < len(nodes)):
            return
        nodes[row], nodes[target] = nodes[target], nodes[row]
        self.load_slave()
        self.nodes_list.setCurrentRow(target)

    # --- parameter editing ---------------------------------------------

    def _clear_params_form(self):
        layout = self.params_form
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                # setParent(None) detaches and hides the widget right away;
                # deleteLater alone leaves it painting over the rebuilt form
                # until the delete is processed (visible as garbled overlap)
                widget.setParent(None)
                widget.deleteLater()
        self._param_widgets = {}

    def render_params(self):
        self._clear_params_form()
        node = self._current_node()
        spec = filters.spec_for(node) if node is not None else None
        self.native_ui_btn.setEnabled(
            bool(node is not None and node.get("kind") == "lv2"
                 and spec and spec.get("has_ui")))
        if node is None:
            # The placeholder lives in the .ui as its own stacked page, so
            # the form never contains anything but real parameter rows
            self.params_stack.setCurrentWidget(self.params_empty_page)
            return
        self.params_stack.setCurrentWidget(self.params_form_page)
        if node.get("kind") == "custom":
            self._render_raw_editor(node)
            return
        spec = filters.spec_for(node)
        params = node.setdefault("params", {})
        specs = (spec or {}).get("params") or []
        if not specs:
            # No catalog knowledge of this node's parameters: fall back to
            # editing whatever parameter values it already carries
            specs = [{"name": k} for k in params]
        for param_spec in specs:
            name = param_spec["name"]
            if name not in params:
                params[name] = param_spec.get("default", 0.0)
            self._add_param_row(name, param_spec, node)

    def _update_param_widgets(self):
        """Push the node's current values into the editor widgets in place.

        Used while a native UI streams changes: rebuilding the whole form on
        every value (or worse, every meter tick) repaints it under the
        user's cursor and makes it impossible to type. Widgets the user is
        interacting with are left alone; their own signals will sync them.
        """
        node = self._current_node()
        if node is None or node.get("kind") == "custom":
            return
        params = node.get("params") or {}
        focus = QApplication.focusWidget()
        for name, widget in self._param_widgets.items():
            if name not in params or widget is None or widget is focus:
                continue
            value = params[name]
            widget.blockSignals(True)
            if isinstance(widget, QLineEdit):
                if widget.text() != str(value if value is not None else ""):
                    widget.setText(str(value if value is not None else ""))
            elif isinstance(widget, QCheckBox):
                widget.setChecked(bool(value))
            elif isinstance(widget, (QSpinBox, QDoubleSpinBox)):
                widget.setValue(float(value))
            widget.blockSignals(False)

    def _add_param_row(self, label, param_spec, node=None):
        layout = self.params_form
        if node is None:
            layout.addRow(label, QWidget())
            return
        name = param_spec["name"]
        value = node["params"].get(name, 0.0)
        if param_spec.get("file"):
            container = QWidget()
            hbox = QHBoxLayout(container)
            hbox.setContentsMargins(0, 0, 0, 0)
            line = QLineEdit(str(value or ""))
            browse = QPushButton("…")
            browse.setToolTip("Browse")
            hbox.addWidget(line)
            hbox.addWidget(browse)
            browse.clicked.connect(
                lambda _checked, l=line: self._browse_file(l))
            line.textChanged.connect(lambda text, n=name: self._set_param(node, n, text))
            layout.addRow(label, container)
            self._param_widgets[name] = line
            return
        if param_spec.get("toggle"):
            check = QCheckBox()
            check.setChecked(bool(value))
            check.toggled.connect(lambda on, n=name: self._set_param(node, n, on))
            layout.addRow(label, check)
            self._param_widgets[name] = check
            return
        if param_spec.get("integer"):
            box = QSpinBox()
            box.setMinimum(int(param_spec.get("min", -(2 ** 31))))
            box.setMaximum(int(param_spec.get("max", 2 ** 31 - 1)))
            box.setValue(int(value))
            box.valueChanged.connect(lambda v, n=name: self._set_param(node, n, v))
            layout.addRow(label, box)
            self._param_widgets[name] = box
            return
        box = QDoubleSpinBox()
        box.setDecimals(3)
        box.setMinimum(float(param_spec.get("min", -1e9)))
        box.setMaximum(float(param_spec.get("max", 1e9)))
        default_step = param_spec.get("step")
        if default_step:
            box.setSingleStep(float(default_step))
        box.setValue(float(value))
        box.valueChanged.connect(lambda v, n=name: self._set_param(node, n, v))
        layout.addRow(label, box)
        self._param_widgets[name] = box

    def _render_raw_editor(self, node):
        editor = QPlainTextEdit()
        editor.setPlainText(json.dumps(node, indent=2))
        editor.textChanged.connect(lambda: self._apply_raw(editor, node))
        self.params_form.addRow("Node (JSON)", editor)

    def _apply_raw(self, editor, node):
        text = editor.toPlainText()
        try:
            parsed = json.loads(text)
        except ValueError as e:
            self.status_label.setText(f"Invalid JSON: {e}")
            return
        self.status_label.setText("")
        if isinstance(parsed, dict):
            node.clear()
            node.update(parsed)

    def _browse_file(self, line_edit):
        path, _filter = QFileDialog.getOpenFileName(self, "Select an impulse response")
        if path:
            line_edit.setText(path)

    def _set_param(self, node, name, value):
        node["params"][name] = value
        self._refresh_current_node_label()

    # --- native UI -----------------------------------------------------

    # Opens the plugin's own UI window (out of process, niced to the lowest
    # priority); every control change it prints updates the node
    def _kill_native_process(self):
        """Stop the current helper and detach from its signals cleanly.

        The finished signal of a killed helper must not clobber the state of
        a newly started one, so every signal is disconnected before the
        kill.
        """
        process = self._native_process
        if process is None:
            return
        self._native_process = None
        self._native_node = None
        for signal, slot in ((process.finished, self._native_ui_finished),
                             (process.readyReadStandardOutput, self._native_ui_output),
                             (process.readyReadStandardError, self._native_ui_error_output),
                             (process.errorOccurred, self._native_ui_failed)):
            try:
                signal.disconnect(slot)
            except TypeError:
                pass
        process.kill()
        process.deleteLater()

    def open_native_ui(self):
        node = self._current_node()
        if node is None or node.get("kind") != "lv2":
            return
        spec = filters.spec_for(node) or {}
        if not spec.get("has_ui"):
            QMessageBox.warning(self, "No native UI",
                                 "This plugin does not provide a UI window.")
            return
        self._kill_native_process()
        self._native_stderr = []

        initial = {}
        symbols = {}
        for param in spec.get("params", []):
            name = param["name"]
            symbol = param.get("symbol") or name
            symbols[symbol] = name
            initial[symbol] = node.setdefault("params", {}).get(
                name, param.get("default", 0.0))

        # The directory that *contains* the pvdm package (this file sits at
        # <root>/pvdm/ui/), so the helper can import it no matter whether the
        # app runs from the project tree or from the installed copy
        package_parent = str(Path(__file__).resolve().parents[2])
        code = (
            "import sys\n"
            f"sys.path.insert(0, {package_parent!r})\n"
            "from pvdm.native_ui import main\n"
            "sys.exit(main())\n"
        )
        process = QProcess(self)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        process.readyReadStandardOutput.connect(self._native_ui_output)
        process.readyReadStandardError.connect(self._native_ui_error_output)
        process.finished.connect(self._native_ui_finished)
        process.errorOccurred.connect(self._native_ui_failed)
        self._native_process = process
        self._native_node = node
        self._native_symbols = symbols
        process.start(sys.executable,
                      ["-c", code, node["plugin"], json.dumps(initial)])
        self.status_label.setText(f"Native UI: {spec.get('name') or node['plugin']}")
        print_formatted(f"Opened the native UI for {node['plugin']}", "info")

    def _native_ui_output(self):
        data = bytes(self._native_process.readAllStandardOutput()).decode()
        node = self._native_node
        for line in data.splitlines():
            try:
                change = json.loads(line)
            except ValueError:
                continue
            name = self._native_symbols.get(change.get("symbol"))
            if node is not None and name is not None:
                node.setdefault("params", {})[name] = change["value"]
                if self._current_node() is node:
                    self._native_refresh.start()

    def _refresh_native_node(self):
        if self._current_node() is self._native_node:
            self._refresh_current_node_label()
            # Update the editors in place: a full rebuild on every streamed
            # value garbled the form and stole focus while typing
            self._update_param_widgets()

    def _native_ui_error_output(self):
        """The helper's stderr, forwarded to the app log and kept for
        failure reports. Reading it also stops the pipe from filling up
        and stalling the helper."""
        lines = bytes(self.sender().readAllStandardError()).decode(
            errors="replace").splitlines()
        self._native_stderr.extend(lines)
        del self._native_stderr[:-30]
        for line in lines:
            if "[native ui]" in line or "[ABORT]" in line:
                print_formatted(f"Native UI: {line}", "warning")
            else:
                print_formatted(f"Native UI stderr: {line}", "debug")

    def _native_ui_finished(self, exit_code, _status):
        if self.sender() is not self._native_process:
            return  # a helper that was killed and replaced; ignore it
        tail = "\n".join(self._native_stderr[-8:])
        self._native_process = None
        self._native_node = None
        if exit_code == 0:
            self.status_label.setText("Native UI closed.")
        else:
            self.status_label.setText(f"Native UI exited with code {exit_code}.")
            print_formatted(
                f"The native UI helper exited with code {exit_code}.", "error")
            QMessageBox.warning(
                self, "Native UI Closed",
                "The plugin's UI window closed unexpectedly "
                f"(exit code {exit_code}).\n\n{tail or 'No details were printed.'}")
        self._refresh_native_node()

    def _native_ui_failed(self, error):
        QMessageBox.warning(self, "Native UI Failed",
                             f"The native UI could not be started: {error}")

    def closeEvent(self, event):
        # Never leave the helper behind when the dialog closes
        self._kill_native_process()
        super().closeEvent(event)

    # --- results -------------------------------------------------------

    def get_data(self):
        """The chains as a ``filters`` list for the device config."""
        entries = []
        for slave in self.info["slaves"]:
            nodes = self.chains.get(slave)
            if nodes:
                entries.append({"slave": slave, "nodes": nodes})
        return entries

    def accept(self):
        for slave, nodes in self.chains.items():
            for i, node in enumerate(nodes):
                if not filters.node_valid(node):
                    print_formatted(f"Invalid filter node {i + 1} for {slave}.", "error")
                    QMessageBox.warning(
                        self, "Invalid Filter",
                        f"Filter {i + 1} on {slave} is not a valid node.")
                    return
        print_formatted(f"Filter chains accepted for {self.device_name}.", "debug")
        super().accept()
