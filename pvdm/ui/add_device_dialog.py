"""Dialog for creating and editing virtual devices."""

from PyQt6 import uic
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QDialog, QListWidgetItem, QMessageBox

from .. import pactl
from ..logging_utils import print_formatted
from . import form_path


class AddDeviceDialog(QDialog):
    """Collects the name, sink name, description and slave sinks of a device."""

    def __init__(self, parent=None):
        super().__init__(parent)
        uic.loadUi(form_path("add_device_dialog.ui"), self)

        self.setWindowIcon(QIcon.fromTheme("audio-card"))

        print_formatted("AddDeviceDialog opened.", "debug")

        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)

        self.load_available_sinks()  # Populates the Available Sinks list

    def load_available_sinks(self):
        sinks = pactl.get_available_sinks()  # Gets all the available devices
        print_formatted(f"Found {len(sinks)} available sinks.", "debug")

        for sink_name, sink_info in sinks.items():  # Goes through each one
            display_text = f"{sink_info['description']}"  # Gets the display name (description)

            item = QListWidgetItem(display_text)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)

            # Sets the state and other properties
            item.setCheckState(Qt.CheckState.Unchecked)
            item.setData(Qt.ItemDataRole.UserRole, sink_name)  # Sets the key to the internal name
            item.setToolTip(f"{sink_name}")

            self.sinks_list.addItem(item)

    def get_data(self):  # Gets and formats the dialog input data
        selected_sinks = []
        for i in range(self.sinks_list.count()):  # Goes through each available sink
            item = self.sinks_list.item(i)
            if item.checkState() == Qt.CheckState.Checked:  # If it's checked adds it to the list
                selected_sinks.append(item.data(Qt.ItemDataRole.UserRole))

        # Puts the data into a dictonary
        data = {
            "name": self.name_input.text().strip(),
            "sink_name": self.sink_input.text().strip(),
            "description": self.desc_input.text().strip(),
            "slaves": selected_sinks,
            "latency_compensate": self.latency_check.isChecked(),
            "extra_args": self.extra_args_input.text().strip(),
            "load_method": "config" if self.load_method_combo.currentIndex() == 1 else "service",
            "common_rate": self.common_rate_check.isChecked()
        }
        print_formatted(f"Dialog data: {data}", "DEBUG")
        return data

    # Handles data validation before saving when accept is pressed
    def accept(self):
        data = self.get_data()

        # Checks for Device Name
        if not data["name"]:
            print_formatted("Validation failed: Device Name is empty.", "error")
            QMessageBox.warning(self, "Validation Error", "Device Name is required.")
            return

        # Checks for Sink Name
        if not data["sink_name"]:
            print_formatted("Validation failed: Sink Name is empty.", "error")
            QMessageBox.warning(self, "Validation Error", "Sink Name is required.")
            return

        # Checks for Selected Sinks
        if not data["slaves"]:
            print_formatted("Validation failed: No slave devices provided.", "error")
            QMessageBox.warning(self, "Validation Error", "At least one slave device is required.")
            return

        # Description is optional, so that isn't checked

        print_formatted(f"Validation passed for device: {data['name']}", "debug")
        super().accept()
