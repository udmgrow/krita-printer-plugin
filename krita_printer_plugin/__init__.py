# SPDX-License-Identifier: GPL-3.0-or-later
"""Krita Printer Plugin entry point."""

from krita import Krita

from .extension import KritaPrinterPluginExtension
from .version import PLUGIN_ID, PLUGIN_NAME, PLUGIN_VERSION  # noqa: F401

Krita.instance().addExtension(KritaPrinterPluginExtension(Krita.instance()))
