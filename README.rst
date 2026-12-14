:orphan:

#############################################
host_xvf_gui: GUI for configuring XVF devices
#############################################

:vendor: XMOS
:version: 0.1.0
:scope: Experimental
:description: Desktop GUI for tuning XVF voice processors
:category: Voice
:keywords: USB, serial interface, utility
:devices: xvf3620

*******
Summary
*******

``host_xvf_gui`` is a desktop application for reading and writing the control registers of an
XVF voice processor over its USB virtual COM port. It is intended for evaluating and tuning the
AFENext signal chain, and for transferring a tuned configuration into the firmware's power-on
settings.

********
Features
********

* Support for XVF3620 (``sw_xvf3620`` USB builds)
* Automatic detection by USB vendor and product ID; nothing is sent to unrelated serial ports
* Register browser with descriptions, units, valid ranges and defaults where available
* Writes are range-checked before sending and read back afterwards, so a value the firmware did
  not apply is reported rather than displayed
* Auto-refresh of the selected register and of a watch list of registers
* Console for individual ``g``/``s`` commands, and script files of commands
* Save the device's settings to a JSON file and apply them again later
* Update the firmware's ``startup_control.xc`` so that it boots with the current settings,
  previewing each change and keeping a backup

See the `user guide <doc/rst/host_xvf_gui.rst>`_ for installation and usage.

************
Known issues
************

* Currently only supports XVF3620 (``sw_xvf3620`` USB builds).
* ``AFENEXT_AGC_INIT_GAIN_DB`` cannot be written through the control interface in lib_afenext 1.0.0:
  the firmware acknowledges the write but has no handler for it. The GUI treats the register as
  read-only.
* The lib_afenext 1.0.0 test suite treats writes to ``AFENEXT_HIGHPASS_CUTOFF`` as unreliable. The
  GUI reads the register back after writing and reports if the value was not applied.
* Control over I2C (the ``INT`` builds of ``sw_xvf3620``) is not supported.

****************
Development repo
****************

* https://github.com/xmos/host_xvf_gui

************************
Host system requirements
************************

* Windows or macOS
* Python 3.10 or later, including Tkinter
* pyserial 3.5 (installed automatically)

**************
Required tools
**************

* XMOS XTC Tools: 15.3.1

*********************************
Required libraries (dependencies)
*********************************

* None

*************************
Related application notes
*************************

* None

*******
Support
*******

This package is supported by XMOS Ltd. Issues can be raised against the software at
`www.xmos.com/support <https://www.xmos.com/support>`_ or using GitHub `issues <https://github.com/xmos/host_xvf_gui/issues>`_.
