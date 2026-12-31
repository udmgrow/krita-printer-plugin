# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for packaging/importing the Krita Printer Plugin and for the Krita glue.

Checks that
  * the built zip is accepted by Krita's own PluginImporter,
  * the zip is English-only and carries version 1.2,
  * ``KritaPrinterPluginExtension`` registers the action and runs the full flow
    (open documents -> projection -> dialog -> PDF / printer) with a lightweight
    fake of the ``krita`` module (the real Krita process is not needed).
"""
from __future__ import annotations

import builtins
import importlib.util
import os
import re
import shutil
import sys
import tempfile
import types
import zipfile

KRITA_DIR = os.environ.get("KRITA_DIR", r"C:\Program Files\Krita")
KRITA_SITE = os.path.join(KRITA_DIR, "lib", "site-packages")
if KRITA_SITE not in sys.path:
    sys.path.insert(0, KRITA_SITE)

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
if PROJECT not in sys.path:
    sys.path.insert(0, PROJECT)

from PyQt6.QtCore import QObject, Qt  # noqa: E402
from PyQt6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PyQt6.QtWidgets import QApplication, QDialog, QMessageBox  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)
TMP = tempfile.mkdtemp(prefix="krita_printer_plugin_install_")
PASS = 0
CYRILLIC = re.compile(r"[\u0400-\u04FF]")


def check(condition, message):
    global PASS
    if not condition:
        raise AssertionError(message)
    PASS += 1
    print("  ok:", message)


def section(title):
    print("[%s]" % title)


# ---------------------------------------------------------------------------
# Fake ``krita`` module
# ---------------------------------------------------------------------------
class FakeSignal:
    def __init__(self):
        self.slots = []

    def connect(self, slot):
        self.slots.append(slot)

    def emit(self, *args):
        for slot in list(self.slots):
            slot(*args)


class FakeAction(QObject):
    def __init__(self):
        super().__init__()
        self.triggered = FakeSignal()


class FakeWindow:
    def __init__(self):
        self.actions = []

    def createAction(self, action_id, text, menu_location=None):
        action = FakeAction()
        self.actions.append((action_id, text, menu_location, action))
        return action


class FakeDoc:
    def __init__(self, image, name="posting-label-1.pdf", filename=r"C:\Downloads\posting-label-1.pdf"):
        self._image = image
        self._name = name
        self._filename = filename
        self.calls = []
        self.done_calls = 0

    def waitForDone(self):
        self.done_calls += 1

    def width(self):
        return self._image.width()

    def height(self):
        return self._image.height()

    def projection(self, x, y, w, h):
        self.calls.append((x, y, w, h))
        return self._image.copy()

    def name(self):
        return self._name

    def fileName(self):
        return self._filename


class FakeExtension(QObject):
    def setup(self):
        pass

    def createActions(self, window):
        pass


class FakeKrita(QObject):
    _instance = None

    def __init__(self):
        super().__init__()
        self.extensions_added = []
        self.active_document = None
        self.active_window = None
        self.open_documents = []

    @classmethod
    def instance(cls):
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @staticmethod
    def getAppDataLocation():
        return TMP

    def addExtension(self, extension):
        self.extensions_added.append(extension)

    def activeDocument(self):
        return self.active_document

    def documents(self):
        return list(self.open_documents)

    def activeWindow(self):
        return self.active_window


def install_krita_stub():
    if "krita" in sys.modules:
        return
    stub = types.ModuleType("krita")
    stub.Extension = FakeExtension
    stub.Krita = FakeKrita
    sys.modules["krita"] = stub


def make_source_image():
    img = QImage(685, 472, QImage.Format.Format_ARGB32)
    img.fill(QColor(255, 255, 255))
    p = QPainter(img)
    p.fillRect(40, 40, 160, 160, QColor(0, 0, 0))
    p.fillRect(485, 40, 160, 160, QColor(0, 0, 0))
    p.end()
    return img


# ---------------------------------------------------------------------------
# 1. zip + Krita PluginImporter
# ---------------------------------------------------------------------------
def test_build_and_import():
    section("build zip + Krita PluginImporter")
    import build_zip

    zip_path = build_zip.build(os.path.join(TMP, "krita_printer_plugin-1.2.zip"))
    check(os.path.isfile(zip_path), "zip built: %s (%d bytes)" % (os.path.basename(zip_path), os.path.getsize(zip_path)))
    with zipfile.ZipFile(zip_path) as zf:
        names = set(zf.namelist())
        bad = [n for n in names if "\\" in n or n.startswith("/") or ".." in n.split("/")]
        check(not bad, "zip has only safe relative paths")
        check("krita_printer_plugin.desktop" in names, "desktop file at archive root")
        check("krita_printer_plugin/" in names, "package directory entry present")
        check("krita_printer_plugin/__init__.py" in names, "__init__.py present")
        for module in ("version.py", "pdf_core.py", "print_dialog.py", "extension.py"):
            check("krita_printer_plugin/" + module in names, "module in zip: " + module)
        for extra in ("README.md", "CHANGELOG.md", "LICENSE"):
            check(extra in names, "extra file in zip: " + extra)
        check(not any("__pycache__" in n or n.endswith((".pyc", ".pyo")) for n in names),
              "no __pycache__/pyc in zip")
        check(not any(n.startswith("print_to_pdf") for n in names), "old plugin name is not present in zip")
        for name in names:
            if name.endswith((".py", ".md", ".desktop", ".txt")):
                text = zf.read(name).decode("utf-8", errors="replace")
                if CYRILLIC.search(text):
                    check(False, "Cyrillic found in zip entry: " + name)
        check(True, "all text entries in zip are English-only (no Cyrillic)")
        version_src = zf.read("krita_printer_plugin/version.py").decode("utf-8")
        check('PLUGIN_VERSION = "1.2"' in version_src and 'PLUGIN_NAME = "Krita Printer Plugin"' in version_src,
              "version.py carries name Krita Printer Plugin and version 1.2")
        desktop_text = zf.read("krita_printer_plugin.desktop").decode("utf-8")
        check("Name=Krita Printer Plugin" in desktop_text and "X-Krita-Plugin-Version=1.2" in desktop_text,
              "desktop file carries the new name and version 1.2")

    # Load Krita's real importer.
    if not hasattr(builtins, "i18n"):
        builtins.i18n = lambda text: text
    importer_file = os.path.join(KRITA_DIR, "share", "krita", "pykrita", "plugin_importer", "plugin_importer.py")
    spec = importlib.util.spec_from_file_location("krita_plugin_importer", importer_file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    PluginImporter = module.PluginImporter

    resources = os.path.join(TMP, "krita_resources")
    os.makedirs(resources, exist_ok=True)
    calls = []

    def confirm(plugin):
        calls.append(plugin["name"])
        return True

    importer = PluginImporter(zip_path, resources, confirm)
    plugins = importer.get_plugin_info()
    check(len(plugins) == 1 and plugins[0]["name"] == "krita_printer_plugin",
          "PluginImporter finds one plugin: %r" % [p["name"] for p in plugins])
    check(plugins[0]["ui_name"] == "Krita Printer Plugin", "plugin UI name = Krita Printer Plugin")
    check(plugins[0]["module"] == "krita_printer_plugin/", "module directory resolved: %r" % plugins[0]["module"])

    imported = importer.import_all()
    check(len(imported) == 1 and not calls, "first import succeeds without overwrite prompt")
    pykrita = os.path.join(resources, "pykrita")
    check(os.path.isfile(os.path.join(pykrita, "krita_printer_plugin.desktop")), "desktop installed to pykrita")
    for rel in ("__init__.py", "version.py", "extension.py", "pdf_core.py", "print_dialog.py"):
        check(os.path.isfile(os.path.join(pykrita, "krita_printer_plugin", rel)),
              "installed: krita_printer_plugin/" + rel)

    # Re-import: Krita asks before overwriting and replaces the package.
    stale = os.path.join(pykrita, "krita_printer_plugin", "stale_file.py")
    with open(stale, "w", encoding="utf-8") as handle:
        handle.write("# old file\n")
    imported2 = PluginImporter(zip_path, resources, confirm).import_all()
    check(len(imported2) == 1 and calls == ["krita_printer_plugin"], "re-import asks for overwrite confirmation")
    check(not os.path.exists(stale), "re-import replaces the old package directory (stale file removed)")

    calls.clear()

    def decline(plugin):
        calls.append(plugin["name"])
        return False

    imported3 = PluginImporter(zip_path, resources, decline).import_all()
    check(imported3 == [] and calls == ["krita_printer_plugin"], "declined overwrite imports nothing")


# ---------------------------------------------------------------------------
# 2. Extension glue
# ---------------------------------------------------------------------------
def test_extension_flow():
    section("extension glue (fake krita module)")
    install_krita_stub()
    from krita_printer_plugin import extension as ext
    from krita_printer_plugin import pdf_core as core
    from krita_printer_plugin import __init__ as plugin_init  # noqa: F401  (registers extension)

    krita_app = FakeKrita.instance()
    check(len(krita_app.extensions_added) == 1
          and isinstance(krita_app.extensions_added[0], ext.KritaPrinterPluginExtension),
          "__init__ registers KritaPrinterPluginExtension via Krita.addExtension")

    ext_obj = ext.KritaPrinterPluginExtension(krita_app)
    window = FakeWindow()
    ext_obj.createActions(window)
    check(len(window.actions) == 1, "one action created")
    action_id, text, location, action = window.actions[0]
    check(action_id == "krita_printer_plugin_action" and text == "Krita Printer Plugin..."
          and location == "tools/scripts",
          "action placed in Tools -> Scripts: %r" % ((action_id, text, location),))
    check(len(action.triggered.slots) == 1, "action connected to handler")

    src = make_source_image()
    out_pdf = os.path.join(TMP, "glue_out.pdf")
    captured = {}

    class FakeDialog:
        def __init__(self, parent, source_image=None, doc_title="", doc_filename="", settings_path=None,
                     documents=None, legacy_settings_path=None, active_index=0):
            self._source = source_image
            captured["init"] = dict(parent=parent, w=source_image.width(), h=source_image.height(),
                                    doc_title=doc_title, doc_filename=doc_filename,
                                    settings_path=settings_path, documents=documents,
                                    legacy_settings_path=legacy_settings_path,
                                    active_index=active_index)
            self._job = core.PrintJob(destination=core.DEST_PDF, path=out_pdf, page_w_mm=58.0,
                                      page_h_mm=40.0, dpi=300, margin_mm=0.0,
                                      scale_mode=core.SCALE_FIT, title="label")

        def exec(self):
            return int(QDialog.DialogCode.Accepted)

        def job(self):
            return self._job

        def source_image(self):
            return self._source

    infos = []
    saved_info = QMessageBox.information
    saved_critical = QMessageBox.critical
    saved_warning = QMessageBox.warning
    saved_dialog = ext.PrintDialog
    QMessageBox.information = staticmethod(lambda *a, **k: infos.append(("info", a[1], a[2])))
    QMessageBox.critical = staticmethod(lambda *a, **k: infos.append(("critical", a[1], a[2])))
    QMessageBox.warning = staticmethod(lambda *a, **k: infos.append(("warning", a[1], a[2])))
    ext.PrintDialog = FakeDialog
    try:
        # No open documents -> friendly message, no crash.
        krita_app.active_document = None
        krita_app.open_documents = []
        ext_obj._on_triggered()
        check(infos and infos[-1][0] == "info" and infos[-1][2] == "No image is open in Krita.",
              "no document -> information message")
        check(not CYRILLIC.search(infos[-1][1] + infos[-1][2]), "message is English-only")

        # Successful PDF flow with active document.
        doc = FakeDoc(src)
        krita_app.active_document = doc
        krita_app.open_documents = [doc]
        ext_obj._on_triggered()
        check(doc.done_calls == 1 and doc.calls == [(0, 0, 685, 472)],
              "document projection requested (0, 0, 685, 472)")
        check(captured["init"]["w"] == 685 and captured["init"]["h"] == 472, "projection image passed to dialog")
        check(captured["init"]["doc_title"] == "posting-label-1.pdf", "document title passed")
        check(captured["init"]["settings_path"] == os.path.join(TMP, "krita_printer_plugin.ini"),
              "settings stored in krita_printer_plugin.ini: %s" % captured["init"]["settings_path"])
        check(captured["init"]["legacy_settings_path"] == os.path.join(TMP, "print_to_pdf.ini"),
              "legacy print_to_pdf.ini path passed for settings migration")
        docs = captured["init"]["documents"]
        check(len(docs) == 1 and docs[0]["label"] == "posting-label-1.pdf",
              "single open image listed for the dialog")
        check(os.path.isfile(out_pdf) and os.path.getsize(out_pdf) > 2000,
              "PDF created by handler (%d bytes)" % os.path.getsize(out_pdf))
        check(infos and infos[-1][0] == "info" and "PDF saved" in infos[-1][2] and out_pdf in infos[-1][2],
              "success message with path")
        check("Page: 58 x 40 mm, 685 x 472 px, 300 dpi." in infos[-1][2], "PDF message shows page details")
        check(not any(kind in ("critical", "warning") for kind, _t, _m in infos), "no error messages")

        # Cancel -> nothing written.
        class CancelDialog(FakeDialog):
            def exec(self):
                return int(QDialog.DialogCode.Rejected)

        os.remove(out_pdf)
        ext.PrintDialog = CancelDialog
        ext_obj._on_triggered()
        check(not os.path.exists(out_pdf), "cancelled dialog leaves no PDF")

        # Empty projection -> error message mentioning all documents.
        ext.PrintDialog = FakeDialog
        empty = QImage()
        krita_app.active_document = FakeDoc(empty)
        krita_app.open_documents = [krita_app.active_document]
        ext_obj._on_triggered()
        check(infos[-1][0] == "critical" and "Could not get an image from any open document" in infos[-1][2],
              "empty projection -> critical message")

        # No active document, but one image is open -> still printable.
        doc2 = FakeDoc(src, name="opened.png", filename=r"C:\Downloads\opened.png")
        krita_app.active_document = None
        krita_app.open_documents = [doc2]
        ext_obj._on_triggered()
        check(doc2.calls == [(0, 0, 685, 472)] and captured["init"]["doc_title"] == "opened.png",
              "no active document -> falls back to the open image")

        # Several open images: active first, all listed, others rendered lazily.
        doc_other = FakeDoc(src, name="other.png", filename=r"C:\Downloads\other.png")
        doc_active = FakeDoc(src, name="active.png", filename=r"C:\Downloads\active.png")
        krita_app.active_document = doc_active
        krita_app.open_documents = [doc_other, doc_active]
        ext_obj._on_triggered()
        docs = captured["init"]["documents"]
        check([d["label"] for d in docs] == ["active.png", "other.png"],
              "all open images listed, active image first: %r" % [d["label"] for d in docs])
        check(docs[0]["image"] is not None and docs[1]["image"] is None and callable(docs[1].get("provider")),
              "other open images are loaded lazily through their provider")
        other_img = docs[1]["provider"]()
        check(other_img.width() == 685 and other_img.height() == 472, "provider renders the other open image")

        # Printer destination: only the message is checked; real printing is not triggered.
        class PrinterDialog(FakeDialog):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self._job = core.PrintJob(destination=core.DEST_PRINTER, printer_name="Fake Printer",
                                          page_w_mm=58.0, page_h_mm=40.0)

        printed = {}
        saved_print = ext.core.print_to_printer

        def fake_print_to_printer(src_image, printer_name, page_w_mm, page_h_mm, **kwargs):
            printed["args"] = (src_image.width(), src_image.height(), printer_name, page_w_mm, page_h_mm)
            printed["kwargs"] = kwargs
            result = {"destination": core.DEST_PRINTER, "printer": printer_name,
                      "px": (1366, 941), "mm": (58.0, 40.0), "page": "58mm x 40mm",
                      "sheet_mm": (58.0, 40.0), "top_center": False, "mode": "exact", "shrunk": False}
            result.update(printed.get("extra", {}))
            return result

        ext.core.print_to_printer = fake_print_to_printer
        ext.PrintDialog = PrinterDialog
        krita_app.active_document = FakeDoc(src)
        krita_app.open_documents = [krita_app.active_document]
        ext_obj._on_triggered()
        check(printed.get("args") == (685, 472, "Fake Printer", 58.0, 40.0),
              "printer destination calls print_to_printer with projected image and page size")
        check(printed.get("kwargs", {}).get("margin_mm") == 0.0
              and printed.get("kwargs", {}).get("scale_mode") == core.SCALE_FIT,
              "printer margins/scale passed through")
        check(infos[-1][0] == "info" and "The job was sent to printer" in infos[-1][2]
              and "Fake Printer" in infos[-1][2],
              "printer success message (native page)")
        check("Page: 58 x 40 mm, 1366 x 941 px." in infos[-1][2], "native page message shows page size")

        printed["extra"] = {"top_center": True, "mode": "top_center", "page": "A4", "sheet_mm": (210.0, 297.0),
                            "px": (1369, 945), "shrunk": False}
        krita_app.active_document = FakeDoc(src)
        krita_app.open_documents = [krita_app.active_document]
        ext_obj._on_triggered()
        msg = infos[-1][2]
        check(infos[-1][0] == "info" and "does not support" in msg and "at actual size" in msg
              and "A4 (210 x 297 mm)" in msg and "top edge" in msg
              and "centred horizontally" in msg,
              "top-centre fallback message: " + msg.replace("\n", " | "))

        printed["extra"] = {"top_center": True, "mode": "top_center", "page": "A4", "sheet_mm": (210.0, 297.0),
                            "px": (4700, 6640), "shrunk": True}
        krita_app.active_document = FakeDoc(src)
        krita_app.open_documents = [krita_app.active_document]
        ext_obj._on_triggered()
        msg = infos[-1][2]
        check("scaled down to fit the printable area" in msg and "at actual size" not in msg,
              "shrunk fallback message: " + msg.replace("\n", " | "))
        check(not any(CYRILLIC.search(m) for _kind, title, m in infos if isinstance(m, str))
              and not any(CYRILLIC.search(title) for _kind, title, _m in infos),
              "all message box texts are English-only")
        ext.core.print_to_printer = saved_print
    finally:
        ext.PrintDialog = saved_dialog
        QMessageBox.information = saved_info
        QMessageBox.critical = saved_critical
        QMessageBox.warning = saved_warning


def main():
    print("tmp:", TMP)
    test_build_and_import()
    test_extension_flow()
    print("\nALL INSTALL/GLUE TESTS PASSED: %d checks" % PASS)
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
