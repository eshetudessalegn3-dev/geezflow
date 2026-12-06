"""GeezFlow version — the SINGLE source of truth.

Every other place that states the version MUST read this value
(or be checked against it by tests/test_packaging_phase9.py):

* ``app/configuration.py`` — ``APP_VERSION`` (re-exported here).
* ``geezflow.spec`` — the PyInstaller build reads this file.
* ``installer/geezflow.iss`` — ``#define MyAppVersion`` must equal
  this string (Inno Setup cannot read Python, so the packaging
  test enforces the equality instead).
* The main window title and the Settings page footer display it.

Bump this ONE string for a release; never hard-code the version
anywhere else.
"""

__version__ = "0.1.0"
VERSION = __version__
