"""Application entry point and command-line handling."""

import argparse
import logging
import sys

from PySide6.QtWidgets import QApplication

from .ui.main_window import PipeWireManager

logger = logging.getLogger("App")

#: The shared single-line log format every handler uses
LOG_FORMAT = "[%(levelname)s] %(name)s at %(asctime)s: %(message)s"


def parse_args(argv=None):
    """Parse the command-line arguments."""
    argparser = argparse.ArgumentParser(prog="pipewire-virtual-device-manager")

    # Enables debug logging if -d or --debug
    argparser.add_argument('-d', '--debug', action='store_true',
                           help='Show debug logging.')

    return argparser.parse_args(argv)


def main(argv=None):
    cmdargs = parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if cmdargs.debug else logging.INFO,
        format=LOG_FORMAT,
    )

    if cmdargs.debug:
        logger.debug("Debug mode enabled!")

    app = QApplication(sys.argv)
    window = PipeWireManager()
    window.show()
    return app.exec()
