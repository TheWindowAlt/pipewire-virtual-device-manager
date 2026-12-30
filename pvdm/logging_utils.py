"""Application logging, built on the standard library.

The same design as elevator-controller-software: every module logs through
its own named logger, and configure() attaches a console handler with the
shared single-line format:

    [LEVEL] Logger name at 2000-01-01 12:00:00,000: message

Levels: INFO by default, DEBUG with -d, and TRACE (a custom tier just
below DEBUG) with -D for the noisiest output.
"""

import logging

#: The advanced debug tier (-D), just below standard DEBUG
TRACE = 5
logging.addLevelName(TRACE, "TRACE")

#: The shared format every handler uses
LOG_FORMAT = "[%(levelname)s] %(name)s at %(asctime)s: %(message)s"


def configure(debug=False, advanced_debug=False):
    """Attach the console handler to the root logger.

    debug enables DEBUG records; advanced_debug (implies debug) also
    enables the TRACE tier.
    """
    if advanced_debug:
        level = TRACE
    elif debug:
        level = logging.DEBUG
    else:
        level = logging.INFO
    logging.basicConfig(level=level, format=LOG_FORMAT)
