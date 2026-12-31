# SPDX-License-Identifier: GPL-3.0-or-later
"""Headless tests for the Krita Printer Plugin (version 1.2).

Run with Python 3.13 and Krita's PyQt6 / Qt DLLs:

    $env:PATH = "C:\\Program Files\\Krita\\bin;$env:PATH"
    $env:QT_QPA_PLATFORM_PLUGIN_PATH = "C:\\Program Files\\Krita\\bin\\platforms"
    python tests\\test_core.py

The Krita-specific glue (extension.py / __init__.py) is tested in
test_plugin_install.py; everything else runs the exact code the plugin uses.
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
import types

KRITA_DIR = os.environ.get("KRITA_DIR", r"C:\Program Files\Krita")
KRITA_SITE = os.path.join(KRITA_DIR, "lib", "site-packages")
if KRITA_SITE not in sys.path:
    sys.path.insert(0, KRITA_SITE)

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
if PROJECT not in sys.path:
    sys.path.insert(0, PROJECT)

from PyQt6.QtCore import QT_VERSION_STR, QObject, QPoint, QSettings, QSizeF, QMarginsF  # noqa: E402
from PyQt6.QtGui import QColor, QImage, QPainter, QPageLayout, QPageSize  # noqa: E402
from PyQt6.QtPrintSupport import QPrinter  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

# Minimal stand-in for Krita's built-in ``krita`` module so the plugin
# package can be imported outside the Krita process.
if "krita" not in sys.modules:
    _krita_stub = types.ModuleType("krita")

    class _Extension(QObject):
        def setup(self):
            pass

        def createActions(self, window):
            pass

    class _Krita(QObject):
        _instance = None

        @classmethod
        def instance(cls):
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

        def addExtension(self, _extension):
            pass

        def activeDocument(self):
            return None

        def documents(self):
            return []

    _krita_stub.Extension = _Extension
    _krita_stub.Krita = _Krita
    sys.modules["krita"] = _krita_stub

from krita_printer_plugin import pdf_core as core  # noqa: E402
from krita_printer_plugin import version as plugin_version  # noqa: E402
from krita_printer_plugin.print_dialog import PrintDialog  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)
TMP = tempfile.mkdtemp(prefix="krita_printer_plugin_test_")

# Optional PDF renderer (PyMuPDF); validates the produced files when available.
fitz = None
for candidate in (os.path.join(os.environ.get("TEMP", ""), "opencode", "pymupdf_lib"),):
    if os.path.isdir(candidate) and candidate not in sys.path:
        sys.path.insert(0, candidate)
try:
    import pymupdf as fitz  # type: ignore
except Exception:
    fitz = None

PASS = 0


def check(condition, message):
    global PASS
    if not condition:
        raise AssertionError(message)
    PASS += 1
    print("  ok:", message)


def make_source_image():
    img = QImage(685, 472, QImage.Format.Format_ARGB32)
    img.fill(QColor(255, 255, 255))
    p = QPainter(img)
    p.fillRect(40, 40, 160, 160, QColor(0, 0, 0))
    p.fillRect(485, 40, 160, 160, QColor(0, 0, 0))
    p.fillRect(240, 90, 200, 60, QColor(0, 0, 0))
    p.fillRect(70, 290, 545, 90, QColor(0, 0, 0))
    p.end()
    return img


def pdf_page_mm(path):
    if fitz is None:
        return None
    doc = fitz.open(path)
    page = doc[0]
    mm = (page.rect.width / 72.0 * 25.4, page.rect.height / 72.0 * 25.4)
    images = page.get_images(full=True)
    doc.close()
    return mm, images


def test_syntax():
    print("[syntax]")
    import py_compile
    for rel in (
        "krita_printer_plugin/__init__.py",
        "krita_printer_plugin/version.py",
        "krita_printer_plugin/extension.py",
        "krita_printer_plugin/pdf_core.py",
        "krita_printer_plugin/print_dialog.py",
        "build_zip.py",
    ):
        py_compile.compile(os.path.join(PROJECT, rel), doraise=True)
        check(True, "compiles: " + rel)


def test_english_only_and_version():
    print("[English only / version 1.2]")
    check(plugin_version.PLUGIN_NAME == "Krita Printer Plugin", "plugin name is Krita Printer Plugin")
    check(plugin_version.PLUGIN_VERSION == "1.2", "plugin version is 1.2")
    check(plugin_version.PLUGIN_ID == "krita_printer_plugin", "plugin id is krita_printer_plugin")
    cyrillic = re.compile(r"[\u0400-\u04FF]")
    files = []
    for dirpath, dirnames, filenames in os.walk(PROJECT):
        dirnames[:] = [d for d in dirnames if d not in ("__pycache__", "dist", ".git")]
        for filename in filenames:
            if filename.endswith((".py", ".md", ".desktop", ".txt")):
                files.append(os.path.join(dirpath, filename))
    check(len(files) >= 8, "found project files to scan: %d" % len(files))
    bad = []
    for path in files:
        text = open(path, encoding="utf-8", errors="replace").read()
        if cyrillic.search(text):
            bad.append(os.path.relpath(path, PROJECT))
    check(not bad, "no Cyrillic characters in plugin sources/docs: %r" % bad)
    desktop = open(os.path.join(PROJECT, "krita_printer_plugin.desktop"), encoding="utf-8").read()
    check("Name=Krita Printer Plugin" in desktop and "X-Krita-Plugin-Version=1.2" in desktop,
          "desktop file carries the new name and version 1.2")
    check("Name[ru]" not in desktop and "Comment[ru]" not in desktop, "no Russian desktop entries")


def test_sizes():
    print("[sizes / validation]")
    check(core.page_pixel_size(58, 40, 300) == (685, 472), "58x40 mm @300dpi -> 685x472 px")
    check(abs(58 / 25.4 * 300 - 685.04) < 0.1, "math sanity")
    for bad in ((0, 40, 0), (210, 297, 105), (210, 297, 200), (58, 40, 20)):
        try:
            core.validate_page(*bad)
            check(False, "validate_page rejected %r" % (bad,))
        except ValueError as exc:
            check(not re.search(r"[\u0400-\u04FF]", str(exc)), "validate_page rejected %r: %s" % (bad, exc))
    try:
        core.compose_page_image(make_source_image(), 210, 297, 1200, 0, core.SCALE_FIT)
        check(False, "pixel limit enforced for A4 @1200dpi")
    except ValueError as exc:
        check("Resolution is too high" in str(exc), "pixel limit enforced for A4 @1200dpi")
    check(core.fmt_mm(58.0) == "58" and core.fmt_mm(58.5) == "58.5", "fmt_mm")
    check(
        core.suggested_filename(r"C:\Users\user\Downloads\posting-label-1.pdf", "", 58, 40)
        == "posting-label-1_58x40mm.pdf",
        "suggested_filename keeps document stem and adds size",
    )
    check(
        core.suggested_filename("", "Image: <test>.kra", 210, 297) == "Image_ _test__210x297mm.pdf",
        "suggested_filename sanitizes forbidden characters",
    )
    check(core.PRESETS[0][0] == "58 x 40 mm - Ozon label", "presets are in English")


def test_any_image_format():
    print("[any image opened in Krita]")
    src = make_source_image()
    formats = [
        ("RGB32", QImage.Format.Format_RGB32),
        ("ARGB32", QImage.Format.Format_ARGB32),
        ("ARGB32_Premultiplied", QImage.Format.Format_ARGB32_Premultiplied),
        ("Grayscale8", QImage.Format.Format_Grayscale8),
        ("RGB16", QImage.Format.Format_RGB16),
        ("RGBA64", QImage.Format.Format_RGBA64),
        ("RGBX64", QImage.Format.Format_RGBX64),
        ("RGBA32FPx4", QImage.Format.Format_RGBA32FPx4),
    ]
    for name, fmt in formats:
        img = src.convertToFormat(fmt)
        check(not img.isNull(), "%s image created" % name)
        prepared = core.prepare_source_image(img)
        check(not prepared.isNull() and prepared.width() == 685 and prepared.height() == 472,
              "%s converted/kept as printable image (%s)" % (name, prepared.format().name))
        out = os.path.join(TMP, "format_%s.pdf" % name)
        res = core.execute_job(
            core.PrintJob(destination=core.DEST_PDF, path=out, page_w_mm=58, page_h_mm=40,
                          dpi=300, margin_mm=0, scale_mode=core.SCALE_FIT, title="format " + name),
            img,
        )
        check(os.path.isfile(out) and os.path.getsize(out) > 2000 and res["px"] == (685, 472),
              "%s prints to a 58x40 mm PDF" % name)

    # Transparency must be blended onto a white page.
    transparent = QImage(100, 100, QImage.Format.Format_ARGB32)
    transparent.fill(QColor(0, 0, 0, 0))
    p = QPainter(transparent)
    p.fillRect(40, 40, 20, 20, QColor(255, 0, 0, 255))
    p.end()
    page = core.compose_page_image(transparent, 58, 40, 300, 0, core.SCALE_FIT)
    check(page.pixelColor(1, 1).name() == "#ffffff", "transparent background becomes white")
    check(page.pixelColor(342, 275).red() > 200 and page.pixelColor(342, 275).green() < 60,
          "opaque red pixel is preserved")
    try:
        core.prepare_source_image(QImage())
        check(False, "empty image rejected")
    except ValueError:
        check(True, "empty image rejected")


def test_label_pdf(src):
    print("[58x40 mm label PDF]")
    page = core.compose_page_image(src, 58, 40, 300, 0, core.SCALE_FIT)
    check((page.width(), page.height()) == (685, 472), "composed page is 685x472 px")
    out = os.path.join(TMP, "label_test.pdf")
    res = core.execute_job(
        core.PrintJob(destination=core.DEST_PDF, path=out, page_w_mm=58, page_h_mm=40,
                      dpi=300, margin_mm=0, scale_mode=core.SCALE_FIT,
                      title="posting-label-60941293-0285-1"),
        src,
    )
    check(os.path.isfile(out) and os.path.getsize(out) > 2000, "PDF written (%d bytes)" % os.path.getsize(out))
    check(res["px"] == (685, 472) and res["dpi"] == 300, "result metadata")
    raw = open(out, "rb").read()
    check(raw.startswith(b"%PDF-1.4") and raw.rstrip().endswith(b"%%EOF"), "PDF header/footer")
    check(b"/MediaBox [0 0 164.4094 113.3858]" in raw, "exact MediaBox 58x40 mm in PDF")
    check(core._pdf_text("Krita Printer Plugin") in raw, "PDF Producer is Krita Printer Plugin")

    info = pdf_page_mm(out)
    if info:
        (w_mm, h_mm), images = info
        check(abs(w_mm - 58.0) < 0.001 and abs(h_mm - 40.0) < 0.001,
              "PyMuPDF page size = %.3f x %.3f mm" % (w_mm, h_mm))
        check(len(images) == 1 and images[0][2:4] == (685, 472), "single 685x472 image XObject")
        doc = fitz.open(out)
        pix = doc[0].get_pixmap(dpi=300)
        check(pix.width >= 685 and pix.height >= 472, "page renders (%d x %d px)" % (pix.width, pix.height))
        doc.close()
    else:
        print("  (PyMuPDF not available: rendered check skipped)")


def test_other_layouts(src):
    print("[other page sizes / scale modes]")
    for name, (w, h, dpi, margin, mode, expect_px) in {
        "a4_fit.pdf": (210, 297, 150, 10, core.SCALE_FIT, (1240, 1754)),
        "a6_fill.pdf": (105, 148, 300, 0, core.SCALE_FILL, (1240, 1748)),
        "photo_stretch.pdf": (100, 150, 300, 5, core.SCALE_STRETCH, (1181, 1772)),
    }.items():
        page = core.compose_page_image(src, w, h, dpi, margin, mode)
        check((page.width(), page.height()) == expect_px, "%s: %dx%d px" % (name, *expect_px))
        path = os.path.join(TMP, name)
        core.write_pdf(page, w, h, path, title=name)
        info = pdf_page_mm(path)
        if info:
            (pw, ph), _images = info
            check(abs(pw - w) < 0.001 and abs(ph - h) < 0.001,
                  "%s page = %.3f x %.3f mm" % (name, pw, ph))
        check(page.pixelColor(1, 1).name() == "#ffffff" or margin == 0,
              "%s has white background/padding" % name)


def test_page_plan():
    print("[printer page planning]")
    sizes = [("A4", 210.0, 297.0), ("58mm x 40mm", 57.86, 39.86), ("3x5", 76.2, 127.0)]
    check(core.match_supported_page(sizes, 58, 40) == ("58mm x 40mm", False),
          "native 58x40 page matched (tolerance)")
    check(core.match_supported_page(sizes, 210, 297) == ("A4", False), "portrait A4 matched")
    check(core.match_supported_page(sizes, 297, 210) == ("A4", True), "landscape A4 matched via swap")
    check(core.match_supported_page(sizes, 100, 100) == (None, False), "unknown size not matched")
    check(core.match_supported_page([("60mm x 40mm", 59.97, 39.86)], 58, 40) == (None, False),
          "60x40 is not mistaken for 58x40")

    plan = core.printer_page_plan("No such printer 12345", 58, 40)
    check(plan["mode"] == "custom" and plan["page"] is None, "unknown printer -> custom plan")

    names = core.available_printers()
    print("  printers:", names)
    if "Brother HL-2030 series" in names:
        p = core.printer_page_plan("Brother HL-2030 series", 58, 40)
        check(p["mode"] == "top_center" and p["name"] == "A4"
              and abs(p["sheet_mm"][0] - 210.0) < 0.6 and abs(p["sheet_mm"][1] - 297.0) < 0.6,
              "Brother: 58x40 is below the hardware minimum -> top-centre on A4")
        p = core.printer_page_plan("Brother HL-2030 series", 210, 297)
        check(p["mode"] == "exact" and p["name"] == "A4" and not p["swap"],
              "Brother: A4 -> exact native page")
        p = core.printer_page_plan("Brother HL-2030 series", 297, 210)
        check(p["mode"] == "exact" and p["swap"], "Brother: A4 landscape -> exact native page, rotated")
        p = core.printer_page_plan("Brother HL-2030 series", 100, 150)
        check(p["mode"] == "custom", "Brother: 100x150 within limits -> custom page")
        hint = core.printer_size_hint("Brother HL-2030 series", 58, 40)
        check("does not support" in hint and "58 x 40" in hint and "A4" in hint
              and "top edge" in hint and "centred horizontally" in hint,
              "hint text: " + hint)
        check(core.printer_size_hint("Brother HL-2030 series", 210, 297) == "",
              "no hint when the page is native")

        tc_plan = core.printer_page_plan("Brother HL-2030 series", 58, 40)
        lay = core.compute_print_layout(tc_plan, 4958, 7016, 4757, 6814, 0.0)
        check(abs(lay["width_px"] - 58.0 * 4958 / 210.0) < 0.01
              and abs(lay["height_px"] - 40.0 * 7016 / 297.0) < 0.01,
              "top-centre layout = 58x40 mm in device px (%.1f x %.1f)" % (lay["width_px"], lay["height_px"]))
        check(abs(lay["width_px"] / 600 * 25.4 - 58.0) < 0.05
              and abs(lay["height_px"] / 600 * 25.4 - 40.0) < 0.05,
              "top-centre layout physical size = 58.0 x 40.0 mm (not scaled to A4)")
        check(not lay["shrunk"], "top-centre layout not shrunk for 58x40 on A4")
        check(abs(lay["offset_x_px"] - (4757.0 - lay["width_px"]) / 2.0) < 0.01
              and lay["offset_y_px"] == 0.0,
              "horizontal centring + top alignment")

        lay_m = core.compute_print_layout(tc_plan, 4958, 7016, 4757, 6814, 3.0)
        check(abs(lay_m["margin_x_px"] - 3.0 * 4958 / 210.0) < 0.01
              and abs(lay_m["margin_y_px"] - 3.0 * 7016 / 297.0) < 0.01,
              "top-centre layout margin scales with the sheet")

        big = dict(tc_plan, requested_mm=(297.0, 420.0))
        lay_big = core.compute_print_layout(big, 4958, 7016, 4757, 6814, 0.0)
        check(lay_big["shrunk"] and lay_big["width_px"] <= 4757.01 and lay_big["height_px"] <= 6814.01,
              "oversized page shrinks to the printable area")
        try:
            core.compute_print_layout(tc_plan, 4958, 7016, 4757, 6814, 25.0)
            check(False, "oversized margin rejected")
        except ValueError as exc:
            check("Margins" in str(exc) and "58" in str(exc), "oversized margin rejected: " + str(exc))

        exact = core.printer_page_plan("Brother HL-2030 series", 297, 210)
        lay_exact = core.compute_print_layout(exact, 7016, 4958, 6813, 4756, 5.0)
        check((lay_exact["width_px"], lay_exact["height_px"]) == (6813.0, 4756.0)
              and abs(lay_exact["margin_x_px"] - 5.0 * 7016 / 297.0) < 0.01,
              "exact landscape plan fills the printable area")

    if "IP-802" in names:
        p = core.printer_page_plan("IP-802", 58, 40)
        check(p["mode"] == "exact" and p["name"] == "58mm x 40mm" and not p["swap"],
              "IP-802: 58x40 is a native driver page (%r)" % (p["name"],))
        check(core.printer_size_hint("IP-802", 58, 40) == "", "IP-802: no fallback hint for 58x40")
        check(core.printer_page_plan("IP-802", 40, 58)["swap"] is True,
              "IP-802: 40x58 -> native 58x40 page rotated")


def test_printer_path(src):
    print("[printer helpers]")
    names = core.available_printers()
    check(isinstance(names, list), "available_printers() returns a list")
    pr = QPrinter(QPrinter.PrinterMode.HighResolution)
    pr.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
    out = os.path.join(TMP, "printer_sim.pdf")
    pr.setOutputFileName(out)
    pr.setPageSize(QPageSize(QSizeF(58, 40), QPageSize.Unit.Millimeter))
    pr.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Unit.Millimeter)
    pr.setFullPage(True)
    painter = QPainter()
    check(painter.begin(pr), "QPainter.begin(QPrinter) works")
    try:
        core.draw_page(painter, src, pr.width(), pr.height(), 0, 0, core.SCALE_FIT)
    finally:
        painter.end()
    check(os.path.isfile(out) and os.path.getsize(out) > 2000, "simulated printer output written")


def test_dialog(src):
    print("[dialog]")
    ini = os.path.join(TMP, "settings.ini")
    doc_file = r"C:\Users\user\Downloads\posting-label-1.pdf"
    dlg = PrintDialog(None, source_image=src, doc_title="posting-label-1.pdf",
                      doc_filename=doc_file, settings_path=ini)
    check(dlg.windowTitle() == "Krita Printer Plugin 1.2", "window title shows Krita Printer Plugin 1.2")
    check(dlg.preset_combo.currentIndex() == 0, "default preset is 58x40 mm")
    check((dlg.width_spin.value(), dlg.height_spin.value()) == (58.0, 40.0), "default size 58x40")
    check(dlg.dpi_spin.value() == 300 and dlg.margin_spin.value() == 0.0, "default dpi/margin")
    check(dlg._destination() == core.DEST_PDF, "default destination is PDF")
    dlg.show()
    APP.processEvents()
    check(dlg.source_box is None and not dlg.doc_combo.isVisible(),
          "single document: hidden Image selector does not float over Destination")
    check(dlg.output_box.title() == "Output" and dlg.page_box.title() == "Page",
          "form is split into separate Output and Page groups")
    dest_y = dlg.dest_combo.mapTo(dlg, QPoint(0, 0)).y()
    file_y = dlg.path_edit.mapTo(dlg, QPoint(0, 0)).y()
    check(dest_y > 0 and file_y >= dest_y + dlg.dest_combo.height(),
          "Destination and File rows are separate, File is below Destination")
    check(dlg.path_edit.cursorPosition() == 0, "path edit shows the beginning of the file name")
    dlg.hide()
    check(dlg.path_edit.text().endswith("posting-label-1_58x40mm.pdf"),
          "default file name: " + os.path.basename(dlg.path_edit.text()))
    check(dlg.ok_button.text() == "Save PDF", "OK button text for PDF")
    check("Document: 685 x 472 px." in dlg.info_label.text(), "info shows document size")
    check("Page: 58 x 40 mm -> 685 x 472 px at 300 dpi." in dlg.info_label.text(), "info shows page")

    dlg.preset_combo.setCurrentIndex(2)
    check((dlg.width_spin.value(), dlg.height_spin.value()) == (210.0, 297.0), "A4 preset applied")
    check(not dlg.width_spin.isEnabled(), "size spins disabled for preset")
    check(dlg.path_edit.text().endswith("_210x297mm.pdf"), "auto path updated for A4")
    check("210" in dlg.info_label.text() and "297" in dlg.info_label.text(), "info label shows A4")

    dlg.preset_combo.setCurrentIndex(core.CUSTOM_PRESET_INDEX)
    check(dlg.width_spin.isEnabled() and dlg.height_spin.isEnabled(), "custom enables spins")
    dlg.width_spin.setValue(100.0)
    dlg.height_spin.setValue(50.0)
    check(dlg.path_edit.text().endswith("_100x50mm.pdf"), "auto path updated for custom size")

    dlg.swap_button.click()
    check((dlg.width_spin.value(), dlg.height_spin.value()) == (50.0, 100.0), "swap works")
    check(dlg.preset_combo.currentIndex() == core.CUSTOM_PRESET_INDEX, "swapped size is custom")

    dlg.preset_combo.setCurrentIndex(0)
    check((dlg.width_spin.value(), dlg.height_spin.value()) == (58.0, 40.0), "back to 58x40")
    dlg.dpi_spin.setValue(300)
    dlg.margin_spin.setValue(0.0)
    out = os.path.join(TMP, "dialog_out.pdf")
    dlg.path_edit.setText(out)
    dlg._on_accept()
    check(dlg.result() == int(PrintDialog.DialogCode.Accepted), "dialog accepted")
    job = dlg.job()
    check(job is not None and job.destination == core.DEST_PDF and job.path == out, "job collected")
    check(dlg.source_image() is src, "dialog exposes the selected source image")
    check(job.page_w_mm == 58.0 and job.page_h_mm == 40.0 and job.dpi == 300 and job.scale_mode == core.SCALE_FIT,
          "job parameters")
    res = core.execute_job(job, dlg.source_image())
    check(os.path.isfile(out) and res["px"] == (685, 472), "job executed -> PDF")

    dlg2 = PrintDialog(None, source_image=src, doc_title="x.png", doc_filename=r"C:\tmp\x.png",
                       settings_path=ini)
    check(dlg2.preset_combo.currentIndex() == 0, "remembered preset")
    check(os.path.dirname(dlg2.path_edit.text()) == TMP, "remembered output directory")
    check(dlg2.path_edit.text().endswith("x_58x40mm.pdf"), "auto file name for new doc")
    check(dlg2._destination() == core.DEST_PDF, "remembered PDF destination")

    # Overwrite confirmation.
    from PyQt6.QtWidgets import QMessageBox
    asked = {"n": 0}
    saved_question = QMessageBox.question

    def fake_question(*args, **kwargs):
        asked["n"] += 1
        return QMessageBox.StandardButton.No if asked["n"] == 1 else QMessageBox.StandardButton.Yes

    QMessageBox.question = staticmethod(fake_question)
    try:
        dlg3 = PrintDialog(None, source_image=src, doc_title="x", doc_filename=doc_file,
                           settings_path=ini)
        dlg3.path_edit.setText(out)
        dlg3._on_accept()
        check(dlg3.result() != int(PrintDialog.DialogCode.Accepted) and asked["n"] == 1,
              "overwrite declined -> dialog stays open")
        dlg3._on_accept()
        check(dlg3.result() == int(PrintDialog.DialogCode.Accepted) and asked["n"] == 2,
              "overwrite confirmed -> dialog accepted")
    finally:
        QMessageBox.question = saved_question

    # Last used printer is preselected; switching printer updates the default.
    names = core.available_printers()
    if len(names) >= 2:
        ini_printer = os.path.join(TMP, "settings_printer.ini")
        d0 = PrintDialog(None, source_image=src, doc_title="x", doc_filename=doc_file,
                         settings_path=ini_printer)
        check(d0._destination() == core.DEST_PDF, "fresh settings: PDF destination by default")
        d0.dest_combo.setCurrentIndex(d0.dest_combo.findData(names[0]))
        d0._on_accept()
        check(d0.job() is not None and d0.job().destination == core.DEST_PRINTER
              and d0.job().printer_name == names[0], "printer job collected without sending")
        d1 = PrintDialog(None, source_image=src, doc_title="x", doc_filename=doc_file,
                         settings_path=ini_printer)
        check(d1._destination() == core.DEST_PRINTER and d1._printer_name() == names[0],
              "last used printer is selected by default: %r" % d1._printer_name())
        check(d1.ok_button.text() == "Print", "OK button text for printer")
        check("Print to printer" in d1.info_label.text(), "printer info text shown")
        check("dpi" not in d1.info_label.text(), "no PDF dpi wording for a printer")
        check(not d1.path_edit.isEnabled() and not d1.dpi_spin.isEnabled(),
              "printer destination disables PDF-only controls")

        d1.dest_combo.setCurrentIndex(d1.dest_combo.findData(names[1]))
        d1._on_accept()
        d2 = PrintDialog(None, source_image=src, doc_title="x", doc_filename=doc_file,
                         settings_path=ini_printer)
        check(d2._destination() == core.DEST_PRINTER and d2._printer_name() == names[1],
              "changed printer becomes the new default: %r" % d2._printer_name())

        d2.dest_combo.setCurrentIndex(0)
        d2.path_edit.setText(os.path.join(TMP, "pdf_after_printer.pdf"))
        d2._on_accept()
        d3 = PrintDialog(None, source_image=src, doc_title="x", doc_filename=doc_file,
                         settings_path=ini_printer)
        check(d3._destination() == core.DEST_PDF, "last PDF destination is remembered")
        store = QSettings(ini_printer, QSettings.Format.IniFormat)
        check(str(store.value("output/last_printer")) == names[1],
              "last printer is kept separately when the last job was PDF")

        # Saved printer is gone: fall back to the kept last printer.
        store.setValue("output/last_destination", "Missing Printer 12345")
        store.sync()
        d4 = PrintDialog(None, source_image=src, doc_title="x", doc_filename=doc_file,
                         settings_path=ini_printer)
        check(d4._destination() == core.DEST_PRINTER and d4._printer_name() == names[1],
              "missing saved printer falls back to the last known printer")

        # Fallback hint on unsupported printer.
        if "Brother HL-2030 series" in names:
            dlg_b = PrintDialog(None, source_image=src, doc_title="x", doc_filename=doc_file,
                                settings_path=ini)
            dlg_b.preset_combo.setCurrentIndex(0)
            dlg_b.dest_combo.setCurrentIndex(dlg_b.dest_combo.findData("Brother HL-2030 series"))
            txt = dlg_b.info_label.text()
            check("does not support" in txt and "58 x 40" in txt and "A4" in txt
                  and "top edge" in txt and "centred horizontally" in txt,
                  "Brother HL-2030 58x40 hint shown: " + txt.replace("\n", " | "))
            dlg_b.dest_combo.setCurrentIndex(0)
            check(dlg_b.dpi_spin.isEnabled() and "dpi" in dlg_b.info_label.text(),
                  "dpi control returns when switching back to PDF")
            check("does not support" not in dlg_b.info_label.text(), "printer hint removed for PDF")
        if "IP-802" in names:
            dlg_i = PrintDialog(None, source_image=src, doc_title="x", doc_filename=doc_file,
                                settings_path=ini)
            dlg_i.preset_combo.setCurrentIndex(0)
            dlg_i.dest_combo.setCurrentIndex(dlg_i.dest_combo.findData("IP-802"))
            check("does not support" not in dlg_i.info_label.text(),
                  "IP-802: no fallback hint for 58x40 (native label page)")
    else:
        print("  (fewer than 2 printers installed: last-printer test skipped)")


def test_documents_and_legacy():
    print("[all open documents / legacy settings]")
    first = make_source_image()
    second = QImage(320, 240, QImage.Format.Format_Grayscale8)
    second.fill(QColor(128, 128, 128))
    calls = []
    docs = [
        {"label": "first.png", "title": "first.png", "filename": r"C:\tmp\first.png", "image": first},
        {"label": "second.jpg", "title": "second.jpg", "filename": r"C:\tmp\second.jpg",
         "provider": lambda: (calls.append(1), second.copy())[1]},
    ]
    ini = os.path.join(TMP, "multi.ini")
    dlg = PrintDialog(None, source_image=first, doc_title="first.png",
                      doc_filename=r"C:\tmp\first.png", settings_path=ini,
                      documents=docs, active_index=0)
    dlg.show()
    APP.processEvents()
    check(dlg.source_box is not None and dlg.doc_combo.isVisible(),
          "several documents: Image selector is visible in its own group")
    doc_bottom = dlg.doc_combo.mapTo(dlg, QPoint(0, 0)).y() + dlg.doc_combo.height()
    dest_top = dlg.dest_combo.mapTo(dlg, QPoint(0, 0)).y()
    check(doc_bottom < dest_top, "Image selector is above Destination and does not overlap it")
    dlg.hide()
    check(dlg.doc_combo.count() == 2 and dlg.doc_combo.currentIndex() == 0,
          "all open images are listed, active one selected")
    check(dlg.doc_combo.itemText(0) == "first.png" and dlg.doc_combo.itemText(1) == "second.jpg",
          "document labels shown in the Image list")
    check("Document: 685 x 472 px." in dlg.info_label.text(), "active document size shown")
    check(dlg.path_edit.text().endswith("first_58x40mm.pdf"), "auto file name for first document")
    dlg.doc_combo.setCurrentIndex(1)
    check(calls == [1], "second document is rendered lazily when selected")
    check(dlg.source_image().width() == 320 and dlg.source_image().height() == 240,
          "selected document image becomes the print source")
    check("Document: 320 x 240 px." in dlg.info_label.text(), "info label follows selected document")
    check(dlg.path_edit.text().endswith("second_58x40mm.pdf"), "auto file name follows selected document")
    dlg.doc_combo.setCurrentIndex(0)
    dlg.doc_combo.setCurrentIndex(1)
    check(len(calls) == 1, "document image is cached after first render")
    out = os.path.join(TMP, "second_doc.pdf")
    dlg.path_edit.setText(out)
    dlg._on_accept()
    check(dlg.result() == int(PrintDialog.DialogCode.Accepted), "dialog accepted for second document")
    check(dlg.job().title == "second.jpg", "job title comes from the selected document")
    res = core.execute_job(dlg.job(), dlg.source_image())
    check(os.path.isfile(out) and res["px"] == (685, 472), "grayscale second document prints to PDF")

    # Legacy "Print to PDF" settings are imported when the new ini does not exist.
    legacy = os.path.join(TMP, "print_to_pdf.ini")
    with open(legacy, "w", encoding="utf-8") as handle:
        handle.write("[page]\nwidth=100\nheight=50\nmargin=1\ndpi=150\nscale=stretch\n\n"
                     "[output]\nlast_dir=%s\nlast_destination=printer\n" % TMP.replace("\\", "/"))
    new_ini = os.path.join(TMP, "migrated.ini")
    dlg_old = PrintDialog(None, source_image=first, doc_title="first.png",
                          doc_filename=r"C:\tmp\first.png", settings_path=new_ini,
                          legacy_settings_path=legacy)
    check((dlg_old.width_spin.value(), dlg_old.height_spin.value()) == (100.0, 50.0),
          "legacy page width/height imported")
    check(dlg_old.margin_spin.value() == 1.0 and dlg_old.dpi_spin.value() == 150,
          "legacy margin/dpi imported")
    check(dlg_old.scale_combo.currentData() == core.SCALE_STRETCH, "legacy scale imported")
    expected_printer = core.default_printer_name() or (core.available_printers() or [""])[0]
    if expected_printer:
        check(dlg_old._destination() == core.DEST_PRINTER and dlg_old._printer_name() == expected_printer,
              "legacy 'printer' destination selects the system default printer: %r" % dlg_old._printer_name())
        dlg_old._on_accept()
        store = QSettings(new_ini, QSettings.Format.IniFormat)
        check(store.contains("page/width") and str(store.value("output/last_destination")) == expected_printer,
              "new settings file created with the selected printer")
    else:
        print("  (no printers installed: legacy printer destination check skipped)")


def main():
    print("Python", sys.version.split()[0], "| Qt", QT_VERSION_STR, "| tmp:", TMP)
    src = make_source_image()
    test_syntax()
    test_english_only_and_version()
    test_sizes()
    test_any_image_format()
    test_label_pdf(src)
    test_other_layouts(src)
    test_page_plan()
    test_printer_path(src)
    test_dialog(src)
    test_documents_and_legacy()
    print("\nALL TESTS PASSED: %d checks" % PASS)


if __name__ == "__main__":
    main()
