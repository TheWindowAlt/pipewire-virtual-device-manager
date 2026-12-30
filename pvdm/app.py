"""Application entry point and command-line handling."""

import argparse
import sys

from PyQt6.QtWidgets import QApplication

import logging

from .logging_utils import configure

logger = logging.getLogger("App")
from .ui.main_window import PipeWireManager


def parse_args(argv=None):
    """Parse the command-line arguments."""
    argparser = argparse.ArgumentParser(prog="pipewire-virtual-device-manager")
    debugmode = argparser.add_mutually_exclusive_group()

    # Enables basic debug mode if -d or --debug
    debugmode.add_argument('-d', '--debug', action='store_true', help='Show basic debugging information.')

    # Enables advanced debug mode if -D or --DEBUG
    debugmode.add_argument('-D', '--DEBUG', action='store_true', help='Show advanced debugging information.')

    return argparser.parse_args(argv)


def main(argv=None):
    cmdargs = parse_args(argv)
    configure(debug=cmdargs.debug, advanced_debug=cmdargs.DEBUG)

    if cmdargs.debug:
        logger.debug("Debug mode enabled!")

    app = QApplication(sys.argv)
    window = PipeWireManager()
    window.show()
    return app.exec()
