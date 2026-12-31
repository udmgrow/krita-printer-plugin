# SPDX-License-Identifier: GPL-3.0-or-later
"""Core logic of the Krita Printer Plugin.

Only PyQt6 and the standard library are used here (no ``krita`` import),
so the module can be tested outside of Krita with the same Qt build.
"""
from __future__ import annotations

import os
import re
import zlib
from dataclasses import dataclass

from PyQt6.QtCore import QMarginsF, QPointF, QRectF, QSizeF, QStandardPaths
from PyQt6.QtGui import QColor, QImage, QPageLayout, QPageSize, QPainter
from PyQt6.QtPrintSupport import QPrinter, QPrinterInfo

from .version import PLUGIN_NAME

MM_PER_INCH = 25.4
#: Safety limit for the raster page (RGB32 = 4 bytes/px) -> ~170 MB.
MAX_PAGE_PIXELS = 45_000_000
#: Driver page sizes are stored in 0.1 mm units, so allow a little slack
#: when matching a requested size against the printer's native sizes.
PAGE_MATCH_TOLERANCE_MM = 0.6

SCALE_FIT = "fit"
SCALE_FILL = "fill"
SCALE_STRETCH = "stretch"
SCALE_MODES = (SCALE_FIT, SCALE_FILL, SCALE_STRETCH)

DEST_PDF = "pdf"
DEST_PRINTER = "printer"

#: (label, width_mm, height_mm); width/height None = custom size.
PRESETS = (
    ("58 x 40 mm - Ozon label", 58.0, 40.0),
    ("40 x 58 mm - portrait", 40.0, 58.0),
    ("A4 - 210 x 297 mm", 210.0, 297.0),
    ("A4 landscape - 297 x 210 mm", 297.0, 210.0),
    ("A5 - 148 x 210 mm", 148.0, 210.0),
    ("A6 - 105 x 148 mm", 105.0, 148.0),
    ("10 x 15 cm - photo", 100.0, 150.0),
    ("Custom", None, None),
)
CUSTOM_PRESET_INDEX = len(PRESETS) - 1


@dataclass
class PrintJob:
    """Everything needed to produce a PDF or to print on a real printer."""

    destination: str = DEST_PDF
    path: str = ""
    printer_name: str = ""
    page_w_mm: float = 58.0
    page_h_mm: float = 40.0
    dpi: int = 300
    margin_mm: float = 0.0
    scale_mode: str = SCALE_FIT
    title: str = ""


# ---------------------------------------------------------------------------
# Image and geometry helpers
# ---------------------------------------------------------------------------

def prepare_source_image(image: QImage | None) -> QImage:
    """Return *image* in a format that QPainter can always paint.

    Krita documents may be grayscale, indexed, 16-bit or float.  Converting
    such images to 8-bit ARGB guarantees that every image opened in Krita can
    be printed, while keeping alpha so transparency blends onto white paper.
    """
    if image is None or image.isNull():
        raise ValueError("The image is empty.")
    fmt = image.format()
    if fmt in (
        QImage.Format.Format_RGB32,
        QImage.Format.Format_ARGB32,
        QImage.Format.Format_ARGB32_Premultiplied,
    ):
        return image
    converted = image.convertToFormat(QImage.Format.Format_ARGB32)
    if converted.isNull():
        raise ValueError("Could not convert the image to a printable format.")
    return converted


def fmt_mm(value: float) -> str:
    """58.0 -> '58', 58.50 -> '58.5'."""
    return ("%.2f" % float(value)).rstrip("0").rstrip(".")


def validate_page(w_mm: float, h_mm: float, margin_mm: float = 0.0) -> None:
    w_mm, h_mm, margin_mm = float(w_mm), float(h_mm), float(margin_mm)
    if w_mm <= 0 or h_mm <= 0:
        raise ValueError("Page width and height must be greater than zero.")
    if w_mm < 1 or h_mm < 1:
        raise ValueError("Minimum page size is 1 x 1 mm.")
    if w_mm > 5000 or h_mm > 5000:
        raise ValueError("Maximum page size is 5000 x 5000 mm.")
    if margin_mm < 0:
        raise ValueError("Margins cannot be negative.")
    if 2.0 * margin_mm >= w_mm or 2.0 * margin_mm >= h_mm:
        raise ValueError(
            "Margins of %s mm do not fit on a %s x %s mm page."
            % (fmt_mm(margin_mm), fmt_mm(w_mm), fmt_mm(h_mm))
        )


def page_pixel_size(w_mm: float, h_mm: float, dpi: int) -> tuple[int, int]:
    dpi = int(dpi)
    if dpi <= 0:
        raise ValueError("DPI resolution must be greater than zero.")
    return (
        max(1, int(round(float(w_mm) / MM_PER_INCH * dpi))),
        max(1, int(round(float(h_mm) / MM_PER_INCH * dpi))),
    )


def draw_page(painter: QPainter, src_image: QImage, page_w_px: int, page_h_px: int,
              margin_x_px: float, margin_y_px: float,
              scale_mode: str = SCALE_FIT) -> None:
    """Paint *src_image* on a white page of *page_w_px* x *page_h_px* pixels."""
    if src_image is None or src_image.isNull():
        raise ValueError("No image to print.")
    if scale_mode not in SCALE_MODES:
        raise ValueError("Unknown scale mode: %r" % (scale_mode,))
    sw, sh = float(src_image.width()), float(src_image.height())
    if sw <= 0 or sh <= 0:
        raise ValueError("The document image is empty.")
    aw = float(page_w_px) - 2.0 * float(margin_x_px)
    ah = float(page_h_px) - 2.0 * float(margin_y_px)
    if aw <= 0 or ah <= 0:
        raise ValueError("Margins exceed the printable area.")

    painter.save()
    try:
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.fillRect(QRectF(0, 0, float(page_w_px), float(page_h_px)), QColor(255, 255, 255))
        src_rect = QRectF(0, 0, sw, sh)
        if scale_mode == SCALE_STRETCH:
            painter.drawImage(QRectF(margin_x_px, margin_y_px, aw, ah), src_image, src_rect)
        else:
            if scale_mode == SCALE_FIT:
                scale = min(aw / sw, ah / sh)
            else:  # SCALE_FILL
                scale = max(aw / sw, ah / sh)
            tw, th = sw * scale, sh * scale
            tx = float(margin_x_px) + (aw - tw) / 2.0
            ty = float(margin_y_px) + (ah - th) / 2.0
            if scale_mode == SCALE_FILL:
                painter.setClipRect(QRectF(margin_x_px, margin_y_px, aw, ah))
            painter.drawImage(QRectF(tx, ty, tw, th), src_image, src_rect)
    finally:
        painter.restore()


def compose_page_image(src_image: QImage, page_w_mm: float, page_h_mm: float,
                       dpi: int = 300, margin_mm: float = 0.0,
                       scale_mode: str = SCALE_FIT) -> QImage:
    """Render the document onto a white page raster (RGB32) for PDF output."""
    validate_page(page_w_mm, page_h_mm, margin_mm)
    src_image = prepare_source_image(src_image)
    pw, ph = page_pixel_size(page_w_mm, page_h_mm, dpi)
    if pw * ph > MAX_PAGE_PIXELS:
        raise ValueError(
            "Resolution is too high: %d x %d px at %d dpi.\n"
            "Reduce DPI or page size." % (pw, ph, int(dpi))
        )
    page = QImage(pw, ph, QImage.Format.Format_RGB32)
    if page.isNull():
        raise MemoryError("Could not allocate memory for a %d x %d px page." % (pw, ph))
    page.fill(QColor(255, 255, 255))
    painter = QPainter(page)
    if not painter.isActive():
        raise RuntimeError("Could not create QPainter for the page.")
    try:
        mx = float(margin_mm) / float(page_w_mm) * pw
        my = float(margin_mm) / float(page_h_mm) * ph
        draw_page(painter, src_image, pw, ph, mx, my, scale_mode)
    finally:
        painter.end()
    return page


# ---------------------------------------------------------------------------
# Minimal exact-size PDF writer (one page, lossless RGB image)
# ---------------------------------------------------------------------------

def _qimage_rgb888_rows(image: QImage) -> tuple[int, int, bytes]:
    rgb = image.convertToFormat(QImage.Format.Format_RGB888)
    w, h = rgb.width(), rgb.height()
    bpl = rgb.bytesPerLine()
    row = w * 3
    ptr = rgb.constBits()
    ptr.setsize(rgb.sizeInBytes())
    raw = bytes(ptr)
    if bpl == row:
        return w, h, raw
    return w, h, b"".join(raw[y * bpl:y * bpl + row] for y in range(h))


def _pdf_text(value: str) -> bytes:
    """PDF text string as UTF-16BE hex (handles any Unicode document title)."""
    return b"<FEFF" + str(value).encode("utf-16-be").hex().upper().encode("ascii") + b">"


def _fmt_pt(value: float) -> str:
    return ("%.4f" % value).rstrip("0").rstrip(".")


def build_pdf_bytes(page_image: QImage, page_w_mm: float, page_h_mm: float,
                    title: str = "", creator: str = PLUGIN_NAME) -> bytes:
    """Build a single-page PDF whose page is exactly *page_w_mm* x *page_h_mm*.

    Qt's QPdfWriter rounds the page size to whole points (58 mm -> 57.86 mm),
    so the PDF is assembled directly: exact MediaBox + Flate-compressed raster.
    """
    if page_image is None or page_image.isNull():
        raise ValueError("No page image for the PDF.")
    validate_page(page_w_mm, page_h_mm)
    w, h, raw = _qimage_rgb888_rows(page_image)
    packed = zlib.compress(raw, 6)
    w_pt = float(page_w_mm) * 72.0 / MM_PER_INCH
    h_pt = float(page_h_mm) * 72.0 / MM_PER_INCH
    w_s, h_s = _fmt_pt(w_pt), _fmt_pt(h_pt)
    content = ("q %s 0 0 %s 0 0 cm /Im0 Do Q\n" % (w_s, h_s)).encode("ascii")

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        ("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %s %s] "
         "/Resources << /XObject << /Im0 4 0 R >> >> /Contents 5 0 R >>" % (w_s, h_s)).encode("ascii"),
        ("<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceRGB "
         "/BitsPerComponent 8 /Filter /FlateDecode /Length %d >>\nstream\n" % (w, h, len(packed))).encode("ascii")
        + packed + b"\nendstream",
        ("<< /Length %d >>\nstream\n" % len(content)).encode("ascii") + content + b"endstream",
        b"<< /Title " + _pdf_text(title) + b" /Producer " + _pdf_text(creator)
        + b" /Creator " + _pdf_text("Krita") + b" >>",
    ]

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for number, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += ("%d 0 obj\n" % number).encode("ascii") + obj + b"\nendobj\n"
    xref = len(out)
    out += ("xref\n0 %d\n" % (len(objects) + 1)).encode("ascii")
    out += b"0000000000 65535 f \n"
    for off in offsets[1:]:
        out += ("%010d 00000 n \n" % off).encode("ascii")
    out += ("trailer\n<< /Size %d /Root 1 0 R /Info 6 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objects) + 1, xref)).encode("ascii")
    return bytes(out)


def write_pdf(page_image: QImage, page_w_mm: float, page_h_mm: float,
              path: str, title: str = "") -> str:
    if not path:
        raise ValueError("No output path for the PDF file.")
    path = os.path.abspath(os.path.expanduser(path))
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    data = build_pdf_bytes(page_image, page_w_mm, page_h_mm, title=title)
    tmp_path = path + ".part"
    try:
        with open(tmp_path, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
    return path


# ---------------------------------------------------------------------------
# Real printer output (via QtPrintSupport / Windows spooler)
# ---------------------------------------------------------------------------

def available_printers() -> list[str]:
    names: list[str] = []
    try:
        for info in QPrinterInfo.availablePrinters():
            name = info.printerName()
            if name:
                names.append(name)
    except Exception:
        pass
    return names


def default_printer_name() -> str:
    try:
        info = QPrinterInfo.defaultPrinter()
        if not info.isNull():
            return info.printerName() or ""
    except Exception:
        pass
    return ""


def _new_printer(printer_name: str) -> QPrinter:
    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    if printer_name:
        printer.setPrinterName(printer_name)
    if not printer.isValid():
        raise RuntimeError(
            'Printer "%s" is not available. Make sure it is connected and not offline.'
            % (printer_name or "default")
        )
    return printer


# ---------------------------------------------------------------------------
# Printer page planning: native page sizes vs. 1:1 at the top-centre of the default sheet
# ---------------------------------------------------------------------------

def match_supported_page(sizes_mm, w_mm: float, h_mm: float,
                         tolerance: float = PAGE_MATCH_TOLERANCE_MM):
    """Find a driver page size equal to *w_mm* x *h_mm*.

    *sizes_mm* is an iterable of ``(key, width_mm, height_mm)``.
    Returns ``(key, swapped)``; *swapped* is True when a portrait page
    size matches the requested landscape size.  ``(None, False)`` is
    returned when nothing fits within *tolerance* millimetres.
    """
    w_mm, h_mm, tolerance = float(w_mm), float(h_mm), float(tolerance)
    items = [(key, float(sw), float(sh)) for key, sw, sh in sizes_mm]
    for key, sw, sh in items:
        if abs(sw - w_mm) <= tolerance and abs(sh - h_mm) <= tolerance:
            return key, False
    for key, sw, sh in items:
        if abs(sw - h_mm) <= tolerance and abs(sh - w_mm) <= tolerance:
            return key, True
    return None, False


def _printer_info(printer_name: str):
    try:
        if printer_name:
            return QPrinterInfo.printerInfo(printer_name)
        return QPrinterInfo.defaultPrinter()
    except Exception:
        return None


def _page_size_mm(page_size) -> tuple[float, float]:
    size = page_size.size(QPageSize.Unit.Millimeter)
    return float(size.width()), float(size.height())


def _custom_plan(w_mm: float, h_mm: float) -> dict:
    return {"mode": "custom", "page": None, "swap": False,
            "name": "Custom (%s x %s mm)" % (fmt_mm(w_mm), fmt_mm(h_mm)),
            "sheet_mm": (float(w_mm), float(h_mm)), "requested_mm": (float(w_mm), float(h_mm))}


def _top_center_plan(info, w_mm: float, h_mm: float) -> dict:
    """Plan for W x H mm at real size: top-aligned, horizontally centred on the default sheet."""
    try:
        pages = [(page, _page_size_mm(page)) for page in info.supportedPageSizes()]
    except Exception:
        pages = []
    default_page = None
    sheet_mm = None
    name = ""
    dw = dh = 0.0
    try:
        default = info.defaultPageSize()
        if hasattr(default, "size"):          # Qt >= 6.9: QPageSize
            dw, dh = _page_size_mm(default)
            name = default.name()
            default_page = default
        else:                                 # older Qt: QSizeF in millimetres
            dw, dh = float(default.width()), float(default.height())
    except Exception:
        dw = dh = 0.0
    if dw > 0 and dh > 0:
        sheet_mm = (dw, dh)
        match, _swap = match_supported_page(
            [(index, size[0], size[1]) for index, (_page, size) in enumerate(pages)], dw, dh
        )
        if match is not None:
            default_page = pages[match][0]
            name = default_page.name()
        elif not name:
            name = "%s x %s mm" % (fmt_mm(dw), fmt_mm(dh))
    if sheet_mm is None:
        sheet_mm, default_page, name = (210.0, 297.0), None, "A4"
    return {"mode": "top_center", "page": default_page, "swap": False, "name": name,
            "sheet_mm": (float(sheet_mm[0]), float(sheet_mm[1])),
            "requested_mm": (float(w_mm), float(h_mm))}


def printer_page_plan(printer_name: str, w_mm: float, h_mm: float,
                      top_center_only: bool = False) -> dict:
    """Decide how a W x H mm page should be printed on *printer_name*.

    Some laser drivers silently output a blank sheet when asked for a
    custom page below the hardware minimum (58 x 40 mm on a Brother HL-2030,
    whose minimum is about 76 x 110 mm, for instance).  The plan has one of
    three modes:

    ``exact``   the driver has a native page size matching W x H mm
                (``page`` is that QPageSize; ``swap`` = landscape);
    ``custom``  the size is not listed but lies within the driver's
                physical limits, so a custom page is requested;
    ``top_center``  the size is unsupported: the document is printed at
                its real physical size at the top edge of the printable
                area of the default sheet, centred horizontally
                (``page``/``sheet_mm``).
    """
    w_mm, h_mm = float(w_mm), float(h_mm)
    validate_page(w_mm, h_mm)
    info = _printer_info(printer_name)
    if info is None or info.isNull():
        return _custom_plan(w_mm, h_mm)
    if top_center_only:
        return _top_center_plan(info, w_mm, h_mm)

    try:
        pages = [(page, _page_size_mm(page)) for page in info.supportedPageSizes()]
    except Exception:
        pages = []
    match, swapped = match_supported_page(
        [(index, size[0], size[1]) for index, (_page, size) in enumerate(pages)], w_mm, h_mm
    )
    if match is not None:
        page = pages[match][0]
        return {"mode": "exact", "page": page, "swap": bool(swapped),
                "name": page.name(), "sheet_mm": (w_mm, h_mm), "requested_mm": (w_mm, h_mm)}

    # No native match: allow a custom page only when it is within the
    # hardware limits reported by the driver (otherwise the job may
    # come out blank).
    try:
        min_sw, min_sh = _page_size_mm(info.minimumPhysicalPageSize())
        max_sw, max_sh = _page_size_mm(info.maximumPhysicalPageSize())
    except Exception:
        min_sw = min_sh = 0.0
        max_sw = max_sh = float("inf")
    tol = PAGE_MATCH_TOLERANCE_MM

    def _fits(pw: float, ph: float) -> bool:
        return (min_sw - tol <= pw <= max_sw + tol) and (min_sh - tol <= ph <= max_sh + tol)

    if _fits(w_mm, h_mm) or _fits(h_mm, w_mm):
        return _custom_plan(w_mm, h_mm)
    return _top_center_plan(info, w_mm, h_mm)


def printer_size_hint(printer_name: str, w_mm: float, h_mm: float) -> str:
    """Note for the dialog when W x H mm cannot be used as a page directly."""
    try:
        plan = printer_page_plan(printer_name, w_mm, h_mm)
    except Exception:
        return ""
    if plan["mode"] != "top_center":
        return ""
    sw, sh = plan["sheet_mm"]
    return ("The printer does not support the %s x %s mm page size - printing at "
            "actual size at the top edge of the %s sheet (%s x %s mm), centred horizontally."
            % (fmt_mm(w_mm), fmt_mm(h_mm), plan["name"], fmt_mm(sw), fmt_mm(sh)))


def compute_print_layout(plan: dict, paper_w_px: float, paper_h_px: float,
                         printable_w_px: float, printable_h_px: float,
                         margin_mm: float = 0.0) -> dict:
    """Pixel geometry of a printer job inside the printable area.

    ``top_center`` plans place the requested page at its physical size
    at the top edge of the printable area, centred horizontally (shrunk
    only if it does not fit); ``exact``/``custom`` plans use the whole
    printable area.  ``offset_x_px``/``offset_y_px`` are the painter
    offsets inside the printable area (zero for exact/custom plans).
    """
    sheet_w, sheet_h = plan["sheet_mm"]
    req_w, req_h = plan["requested_mm"]
    if paper_w_px <= 0 or paper_h_px <= 0 or printable_w_px <= 0 or printable_h_px <= 0:
        raise RuntimeError("The printer returned an invalid page size.")
    if sheet_w <= 0 or sheet_h <= 0:
        raise RuntimeError("The printer returned an invalid sheet size.")
    ppm_x = float(paper_w_px) / float(sheet_w)
    ppm_y = float(paper_h_px) / float(sheet_h)
    if plan["mode"] == "top_center":
        target_w = float(req_w) * ppm_x
        target_h = float(req_h) * ppm_y
        factor = min(1.0, float(printable_w_px) / target_w, float(printable_h_px) / target_h)
        width_px, height_px = target_w * factor, target_h * factor
        offset_x_px = (float(printable_w_px) - width_px) / 2.0
        offset_y_px = 0.0                     # top edge of the printable area
        margin_x_px = float(margin_mm) * ppm_x * factor
        margin_y_px = float(margin_mm) * ppm_y * factor
        shrunk = factor < 0.999
    else:
        width_px, height_px = float(printable_w_px), float(printable_h_px)
        offset_x_px = offset_y_px = 0.0
        margin_x_px = float(margin_mm) * ppm_x
        margin_y_px = float(margin_mm) * ppm_y
        shrunk = False
    if 2.0 * margin_x_px >= width_px or 2.0 * margin_y_px >= height_px:
        raise ValueError(
            "Margins of %s mm do not fit in the printer printable area (%s x %s mm)."
            % (fmt_mm(margin_mm), fmt_mm(width_px / ppm_x), fmt_mm(height_px / ppm_y))
        )
    return {"width_px": width_px, "height_px": height_px,
            "offset_x_px": offset_x_px, "offset_y_px": offset_y_px,
            "margin_x_px": margin_x_px, "margin_y_px": margin_y_px,
            "ppm_x": ppm_x, "ppm_y": ppm_y, "shrunk": shrunk}


def _apply_printer_page(printer: QPrinter, plan: dict, page_w_mm: float, page_h_mm: float,
                        printer_name: str) -> dict:
    """Apply *plan* to the QPrinter; fall back to ``top_center`` if rejected."""
    def _set_sheet(sheet_plan: dict) -> None:
        sw, sh = sheet_plan["sheet_mm"]
        printer.setPageOrientation(
            QPageLayout.Orientation.Portrait if sw <= sh else QPageLayout.Orientation.Landscape
        )
        if sheet_plan["page"] is not None:
            printer.setPageSize(sheet_plan["page"])

    mode = plan["mode"]
    if mode == "exact":
        printer.setPageOrientation(
            QPageLayout.Orientation.Landscape if plan["swap"] else QPageLayout.Orientation.Portrait
        )
        if plan["page"] is not None and printer.setPageSize(plan["page"]):
            return plan
    elif mode == "custom":
        printer.setPageOrientation(QPageLayout.Orientation.Portrait)
        custom = QPageSize(QSizeF(float(page_w_mm), float(page_h_mm)), QPageSize.Unit.Millimeter,
                           "KritaPrint", QPageSize.SizeMatchPolicy.ExactMatch)
        if printer.setPageSize(custom):
            return plan
    elif mode == "top_center":
        if plan["page"] is None:
            return plan
        sw, sh = plan["sheet_mm"]
        printer.setPageOrientation(
            QPageLayout.Orientation.Portrait if sw <= sh else QPageLayout.Orientation.Landscape
        )
        if printer.setPageSize(plan["page"]):
            return plan
    else:
        return plan

    # The driver rejected the page size: print 1:1 at the top-centre of the default sheet.
    fallback = printer_page_plan(printer_name, page_w_mm, page_h_mm, top_center_only=True)
    _set_sheet(fallback)
    return fallback


def print_to_printer(src_image: QImage, printer_name: str, page_w_mm: float, page_h_mm: float,
                     margin_mm: float = 0.0, scale_mode: str = SCALE_FIT,
                     title: str = "") -> dict:
    """Send the document to a real printer.

    If the printer cannot use W x H mm as a page size, the document is
    printed at its real physical size at the top edge of the printable
    area of the printer's default sheet, centred horizontally, instead
    of asking the driver for an unsupported custom page (which may
    produce blank pages).
    """
    validate_page(page_w_mm, page_h_mm, margin_mm)
    src_image = prepare_source_image(src_image)
    if scale_mode not in SCALE_MODES:
        raise ValueError("Unknown scale mode: %r" % (scale_mode,))
    printer = _new_printer(printer_name)
    name = printer.printerName() or printer_name
    plan = printer_page_plan(name, page_w_mm, page_h_mm)
    printer.setOutputFormat(QPrinter.OutputFormat.NativeFormat)
    printer.setDocName(title or "Krita document")
    printer.setFullPage(False)          # painter origin = top-left of printable area
    plan = _apply_printer_page(printer, plan, page_w_mm, page_h_mm, name)
    printer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Unit.Millimeter)
    paper = printer.paperRect(QPrinter.Unit.DevicePixel)
    printable = printer.pageRect(QPrinter.Unit.DevicePixel)
    layout = compute_print_layout(plan, paper.width(), paper.height(),
                                  printable.width(), printable.height(), margin_mm)
    painter = QPainter()
    if not painter.begin(printer):
        raise RuntimeError('Could not start printing on printer "%s".' % (name or "default"))
    try:
        painter.save()
        try:
            painter.translate(QPointF(layout["offset_x_px"], layout["offset_y_px"]))
            draw_page(painter, src_image, layout["width_px"], layout["height_px"],
                      layout["margin_x_px"], layout["margin_y_px"], scale_mode)
        finally:
            painter.restore()
    finally:
        painter.end()
    if printer.printerState() == QPrinter.PrinterState.Error:
        raise RuntimeError(
            'Printer "%s" reported a print error. Make sure it is on, connected, '
            "and has no stuck jobs in the queue." % name
        )
    sheet_w, sheet_h = plan["sheet_mm"]
    return {"destination": DEST_PRINTER, "printer": name,
            "mm": (float(page_w_mm), float(page_h_mm)),
            "px": (int(round(layout["width_px"])), int(round(layout["height_px"]))),
            "page": plan["name"], "sheet_mm": (float(sheet_w), float(sheet_h)),
            "top_center": plan["mode"] == "top_center", "mode": plan["mode"],
            "shrunk": bool(layout["shrunk"])}


def execute_job(job: PrintJob, src_image: QImage) -> dict:
    """Run a PrintJob: write the PDF file or send the page to a printer."""
    validate_page(job.page_w_mm, job.page_h_mm, job.margin_mm)
    src_image = prepare_source_image(src_image)
    if job.destination == DEST_PDF:
        page = compose_page_image(src_image, job.page_w_mm, job.page_h_mm,
                                  job.dpi, job.margin_mm, job.scale_mode)
        path = write_pdf(page, job.page_w_mm, job.page_h_mm, job.path, title=job.title)
        return {"destination": DEST_PDF, "path": path, "px": (page.width(), page.height()),
                "dpi": int(job.dpi), "mm": (float(job.page_w_mm), float(job.page_h_mm))}
    if job.destination == DEST_PRINTER:
        return print_to_printer(src_image, job.printer_name, job.page_w_mm, job.page_h_mm,
                                margin_mm=job.margin_mm, scale_mode=job.scale_mode, title=job.title)
    raise ValueError("Unknown print destination: %r" % (job.destination,))


# ---------------------------------------------------------------------------
# File name helpers
# ---------------------------------------------------------------------------

def default_output_dir() -> str:
    try:
        loc = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
    except Exception:
        loc = ""
    if loc and os.path.isdir(loc):
        return loc
    return os.path.expanduser("~")


def _safe_stem(text: str) -> str:
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", text or "").strip(" .")
    return text or "document"


def _dims_tag(w_mm: float, h_mm: float) -> str:
    return "%gx%gmm" % (round(float(w_mm), 2), round(float(h_mm), 2))


def suggested_filename(doc_filename: str, doc_title: str, w_mm: float, h_mm: float) -> str:
    stem = ""
    if doc_filename:
        stem = os.path.splitext(os.path.basename(doc_filename))[0]
    if not stem and doc_title:
        stem = os.path.splitext(doc_title)[0] or doc_title
    stem = _safe_stem(stem)
    return "%s_%s.pdf" % (stem, _dims_tag(w_mm, h_mm))
