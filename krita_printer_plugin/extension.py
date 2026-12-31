# SPDX-License-Identifier: GPL-3.0-or-later
"""Krita glue for the Krita Printer Plugin."""
from __future__ import annotations

import os
import traceback

from krita import Extension, Krita
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QDialog, QMessageBox

from . import pdf_core as core
from .print_dialog import PrintDialog
from .version import PLUGIN_NAME

SETTINGS_FILE = "krita_printer_plugin.ini"
LEGACY_SETTINGS_FILE = "print_to_pdf.ini"


class KritaPrinterPluginExtension(Extension):
    """Adds Tools -> Scripts -> Krita Printer Plugin..."""

    def __init__(self, parent):
        super().__init__(parent)
        self._parent = parent

    def setup(self) -> None:
        pass

    def createActions(self, window) -> None:
        if window is None:
            return
        action = window.createAction(
            "krita_printer_plugin_action", "Krita Printer Plugin...", "tools/scripts"
        )
        if action is not None:
            action.triggered.connect(self._on_triggered)

    # ------------------------------------------------------------------
    @staticmethod
    def _parent_widget():
        try:
            win = Krita.instance().activeWindow()
            return win.qwindow() if win is not None else None
        except Exception:
            return None

    @staticmethod
    def _doc_key(doc):
        try:
            return (
                doc.name() or "",
                doc.fileName() or "",
                int(doc.width()),
                int(doc.height()),
            )
        except Exception:
            return None

    @classmethod
    def _open_documents(cls) -> list:
        """Return every image opened in Krita, with the active one first."""
        app = Krita.instance()
        try:
            active = app.activeDocument()
        except Exception:
            active = None
        try:
            open_docs = list(app.documents() or [])
        except Exception:
            open_docs = []

        ordered = []
        seen = set()
        candidates = ([active] if active is not None else []) + open_docs
        for doc in candidates:
            if doc is None:
                continue
            key = cls._doc_key(doc)
            if key is not None:
                if key in seen:
                    continue
                seen.add(key)
            ordered.append(doc)
        return ordered

    @staticmethod
    def _document_label(doc, index: int) -> str:
        try:
            name = doc.name() or ""
        except Exception:
            name = ""
        if not name:
            try:
                name = os.path.basename(doc.fileName() or "")
            except Exception:
                name = ""
        return name or ("Untitled %d" % (index + 1))

    @staticmethod
    def _extract_image(doc):
        """Render the visible projection of any open document as a printable image."""
        doc.waitForDone()
        width, height = int(doc.width()), int(doc.height())
        if width <= 0 or height <= 0:
            raise ValueError("The document has no image area.")
        image = doc.projection(0, 0, width, height)
        if image is None or image.isNull():
            doc.waitForDone()
            image = doc.projection(0, 0, width, height)
        if image is None or image.isNull():
            raise RuntimeError("Krita returned an empty image for this document.")
        return core.prepare_source_image(image)

    @staticmethod
    def _settings_paths():
        try:
            app_data = Krita.getAppDataLocation()
        except Exception:
            app_data = None
        if not app_data:
            return None, None
        return (
            os.path.join(app_data, SETTINGS_FILE),
            os.path.join(app_data, LEGACY_SETTINGS_FILE),
        )

    def _on_triggered(self, *_args) -> None:
        parent = self._parent_widget()
        docs = self._open_documents()
        if not docs:
            QMessageBox.information(parent, PLUGIN_NAME, "No image is open in Krita.")
            return

        # Find the first document that can actually be rendered (normally the
        # active one) so that printing still works if one tab cannot be read.
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        image = None
        first_index = 0
        last_error = ""
        try:
            for index, doc in enumerate(docs):
                try:
                    image = self._extract_image(doc)
                    first_index = index
                    break
                except Exception as exc:
                    last_error = "%s: %s" % (type(exc).__name__, exc)
        finally:
            QApplication.restoreOverrideCursor()

        if image is None:
            QMessageBox.critical(
                parent, PLUGIN_NAME,
                "Could not get an image from any open document.\n%s" % last_error
            )
            return

        if first_index:
            docs = [docs[first_index]] + docs[:first_index] + docs[first_index + 1:]

        entries = []
        used_labels: dict[str, int] = {}
        for index, doc in enumerate(docs):
            label = self._document_label(doc, index)
            count = used_labels.get(label, 0) + 1
            used_labels[label] = count
            if count > 1:
                label = "%s (%d)" % (label, count)
            try:
                title = doc.name() or label
                filename = doc.fileName() or ""
            except Exception:
                title, filename = label, ""
            entry = {"label": label, "title": title, "filename": filename}
            if index == 0:
                entry["image"] = image
            else:
                entry["image"] = None
                entry["provider"] = (lambda d=doc: self._extract_image(d))
            entries.append(entry)

        settings_path, legacy_settings_path = self._settings_paths()
        try:
            dialog = PrintDialog(
                parent,
                source_image=image,
                doc_title=entries[0]["title"],
                doc_filename=entries[0]["filename"],
                settings_path=settings_path,
                documents=entries,
                legacy_settings_path=legacy_settings_path,
                active_index=0,
            )
        except Exception:
            QMessageBox.critical(
                parent, PLUGIN_NAME,
                "Print dialog error:\n" + traceback.format_exc(limit=4)
            )
            return

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        job = dialog.job()
        if job is None:
            return
        selected_image = dialog.source_image()
        if selected_image is None or selected_image.isNull():
            QMessageBox.warning(parent, PLUGIN_NAME, "No image is selected for printing.")
            return

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            result = core.execute_job(job, selected_image)
        except Exception as exc:
            QMessageBox.critical(
                parent, PLUGIN_NAME,
                "Printing failed:\n%s" % exc
            )
            return
        finally:
            QApplication.restoreOverrideCursor()

        w_mm, h_mm = result.get("mm", (job.page_w_mm, job.page_h_mm))
        size_text = "%s x %s mm" % (core.fmt_mm(w_mm), core.fmt_mm(h_mm))
        px = result.get("px")
        px_text = (", %d x %d px" % (px[0], px[1])) if px else ""
        if job.destination == core.DEST_PDF:
            QMessageBox.information(
                parent, PLUGIN_NAME,
                "PDF saved:\n%s\n\nPage: %s%s, %d dpi."
                % (result.get("path", job.path), size_text, px_text, int(result.get("dpi", job.dpi)))
            )
        else:
            if result.get("top_center"):
                sheet_mm = result.get("sheet_mm") or (w_mm, h_mm)
                sheet_text = "%s x %s mm" % (core.fmt_mm(sheet_mm[0]), core.fmt_mm(sheet_mm[1]))
                page_name = result.get("page") or ""
                if page_name:
                    sheet_text = "%s (%s)" % (page_name, sheet_text)
                mode_text = ("scaled down to fit the printable area" if result.get("shrunk")
                             else "at actual size")
                QMessageBox.information(
                    parent, PLUGIN_NAME,
                    'The job was sent to printer "%s".\n'
                    "The printer does not support the %s page size - printed %s "
                    "at the top edge of the %s sheet, centred horizontally."
                    % (job.printer_name, size_text, mode_text, sheet_text)
                )
            else:
                QMessageBox.information(
                    parent, PLUGIN_NAME,
                    'The job was sent to printer "%s".\nPage: %s%s.'
                    % (job.printer_name, size_text, px_text)
                )
