# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings dialog of the Krita Printer Plugin (PyQt6 only)."""
from __future__ import annotations

import os

from PyQt6.QtCore import QSettings, Qt
from PyQt6.QtGui import QImage
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from . import pdf_core as core
from .version import PLUGIN_NAME, PLUGIN_VERSION


def _to_float(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _to_int(value, default: int) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return int(default)


class PrintDialog(QDialog):
    """Dialog that collects a :class:`pdf_core.PrintJob` for one open image."""

    def __init__(self, parent=None, source_image: QImage | None = None,
                 doc_title: str = "", doc_filename: str = "",
                 settings_path: str | None = None,
                 documents: list[dict] | None = None,
                 legacy_settings_path: str | None = None,
                 active_index: int = 0):
        super().__init__(parent)
        self._settings_path = settings_path
        self._legacy_settings_path = legacy_settings_path
        self._job: core.PrintJob | None = None
        self._syncing = True
        self._auto_path = ""
        self._last_dir = core.default_output_dir()

        raw_documents = list(documents) if documents else [{
            "label": doc_title or "Krita document",
            "title": doc_title or "Krita document",
            "filename": doc_filename or "",
            "image": source_image,
        }]
        self._documents: list[dict] = []
        for index, item in enumerate(raw_documents):
            entry = dict(item)
            title = entry.get("title") or "Krita document"
            filename = entry.get("filename") or ""
            entry["title"] = title
            entry["filename"] = filename
            entry["label"] = entry.get("label") or title or ("Document %d" % (index + 1))
            entry.setdefault("image", None)
            self._documents.append(entry)

        self._current_doc_index = min(max(int(active_index), 0), len(self._documents) - 1)
        entry = self._documents[self._current_doc_index]
        if entry.get("image") is None and self._current_doc_index == 0 and source_image is not None:
            entry["image"] = source_image
        self._source = entry.get("image")
        self._doc_title = entry["title"]
        self._doc_filename = entry["filename"]

        self.setWindowTitle("%s %s" % (PLUGIN_NAME, PLUGIN_VERSION))
        self.setModal(True)
        self.setMinimumWidth(580)
        self._build_ui()
        self._load_settings()
        self._syncing = False
        self._connect_signals()
        self._update_state()

    # ------------------------------------------------------------------ UI
    @staticmethod
    def _make_form() -> QFormLayout:
        form = QFormLayout()
        form.setContentsMargins(12, 10, 12, 12)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        return form

    @staticmethod
    def _configure_combo(combo: QComboBox) -> None:
        """Long item texts must not stretch the dialog or push other widgets."""
        combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        combo.setMinimumContentsLength(18)

    def _build_ui(self) -> None:
        self.doc_combo = QComboBox(self)
        for entry in self._documents:
            self.doc_combo.addItem(entry["label"])
        self.doc_combo.setCurrentIndex(self._current_doc_index)
        self._configure_combo(self.doc_combo)

        self.dest_combo = QComboBox(self)
        self.dest_combo.addItem("PDF file", core.DEST_PDF)
        for name in core.available_printers():
            self.dest_combo.addItem("Printer: %s" % name, name)
        self._configure_combo(self.dest_combo)

        self.path_edit = QLineEdit(self)
        self.path_edit.setMinimumWidth(160)
        self.browse_button = QPushButton("Browse...", self)
        self.browse_button.setAutoDefault(False)
        file_row = QHBoxLayout()
        file_row.setContentsMargins(0, 0, 0, 0)
        file_row.setSpacing(6)
        file_row.addWidget(self.path_edit, 1)
        file_row.addWidget(self.browse_button)

        self.preset_combo = QComboBox(self)
        for title, _w, _h in core.PRESETS:
            self.preset_combo.addItem(title)
        self._configure_combo(self.preset_combo)

        self.width_spin = QDoubleSpinBox(self)
        self.height_spin = QDoubleSpinBox(self)
        for spin in (self.width_spin, self.height_spin):
            spin.setRange(1.0, 5000.0)
            spin.setDecimals(2)
            spin.setSingleStep(0.5)
            spin.setSuffix(" mm")
            spin.setKeyboardTracking(False)
        self.swap_button = QPushButton("Swap", self)
        self.swap_button.setToolTip("Swap width and height")
        self.swap_button.setFixedWidth(54)
        self.swap_button.setAutoDefault(False)
        size_row = QHBoxLayout()
        size_row.setContentsMargins(0, 0, 0, 0)
        size_row.addWidget(self.width_spin)
        size_row.addWidget(QLabel("x", self))
        size_row.addWidget(self.height_spin)
        size_row.addWidget(self.swap_button)
        size_row.addStretch(1)

        self.scale_combo = QComboBox(self)
        self.scale_combo.addItem("Fit (keep proportions)", core.SCALE_FIT)
        self.scale_combo.addItem("Fill (crop edges)", core.SCALE_FILL)
        self.scale_combo.addItem("Stretch to fill page", core.SCALE_STRETCH)
        self._configure_combo(self.scale_combo)

        self.margin_spin = QDoubleSpinBox(self)
        self.margin_spin.setRange(0.0, 500.0)
        self.margin_spin.setDecimals(2)
        self.margin_spin.setSingleStep(0.5)
        self.margin_spin.setSuffix(" mm")
        self.margin_spin.setKeyboardTracking(False)

        self.dpi_spin = QSpinBox(self)
        self.dpi_spin.setRange(72, 1200)
        self.dpi_spin.setSingleStep(1)
        self.dpi_spin.setSuffix(" dpi")
        self.dpi_spin.setKeyboardTracking(False)

        # Image selector: only shown when more than one document is open.
        # When hidden it must not stay a free-floating child of the dialog.
        self.source_box: QGroupBox | None = None
        if len(self._documents) > 1:
            self.source_box = QGroupBox("Image", self)
            source_form = self._make_form()
            source_form.addRow("Document:", self.doc_combo)
            self.source_box.setLayout(source_form)
        else:
            self.doc_combo.setVisible(False)

        self.output_box = QGroupBox("Output", self)
        output_form = self._make_form()
        output_form.addRow("Destination:", self.dest_combo)
        output_form.addRow("File:", file_row)
        self.output_box.setLayout(output_form)

        self.page_box = QGroupBox("Page", self)
        page_form = self._make_form()
        page_form.addRow("Page size:", self.preset_combo)
        page_form.addRow("Size:", size_row)
        page_form.addRow("Scale:", self.scale_combo)
        page_form.addRow("Margins:", self.margin_spin)
        page_form.addRow("Resolution:", self.dpi_spin)
        self.page_box.setLayout(page_form)

        self.info_label = QLabel(self)
        self.info_label.setWordWrap(True)
        self.info_label.setTextFormat(Qt.TextFormat.PlainText)
        self.info_label.setMinimumHeight(38)
        self.info_label.setContentsMargins(2, 0, 2, 0)

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self
        )
        self.button_box.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancel")
        self.ok_button = self.button_box.button(QDialogButtonBox.StandardButton.Ok)
        self.ok_button.setDefault(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)
        if self.source_box is not None:
            layout.addWidget(self.source_box)
        layout.addWidget(self.output_box)
        layout.addWidget(self.page_box)
        layout.addWidget(self.info_label)
        layout.addWidget(self.button_box)

    def _connect_signals(self) -> None:
        self.doc_combo.currentIndexChanged.connect(self._on_document_changed)
        self.dest_combo.currentIndexChanged.connect(self._update_state)
        self.preset_combo.currentIndexChanged.connect(self._on_preset_changed)
        self.width_spin.valueChanged.connect(self._on_size_changed)
        self.height_spin.valueChanged.connect(self._on_size_changed)
        self.swap_button.clicked.connect(self._on_swap)
        self.scale_combo.currentIndexChanged.connect(self._update_info)
        self.margin_spin.valueChanged.connect(self._update_info)
        self.dpi_spin.valueChanged.connect(self._update_info)
        self.browse_button.clicked.connect(self._browse)
        self.button_box.accepted.connect(self._on_accept)
        self.button_box.rejected.connect(self.reject)

    # ------------------------------------------------------------ settings
    def _settings(self) -> QSettings:
        if self._settings_path:
            return QSettings(self._settings_path, QSettings.Format.IniFormat)
        return QSettings("krita-printer-plugin", "settings")

    def _legacy_settings(self) -> QSettings | None:
        path = self._legacy_settings_path
        if path and os.path.isfile(path):
            return QSettings(path, QSettings.Format.IniFormat)
        return None

    @staticmethod
    def _stored(store: QSettings, legacy: QSettings | None, key: str, default):
        if store.contains(key):
            return store.value(key)
        if legacy is not None and legacy.contains(key):
            return legacy.value(key)
        return default

    def _select_initial_destination(self, last_dest: str, last_printer: str) -> int:
        """Pick the destination used last time; for printers keep the exact printer."""
        available = [self.dest_combo.itemData(i) for i in range(1, self.dest_combo.count())]
        if last_dest and last_dest != core.DEST_PDF:
            candidates: list[str] = []
            # New format stores the printer name itself; "printer" is the old marker.
            if last_dest != core.DEST_PRINTER:
                candidates.append(last_dest)
            if last_printer:
                candidates.append(last_printer)
            default_name = core.default_printer_name()
            if default_name:
                candidates.append(default_name)
            candidates.extend(available)
            for candidate in candidates:
                index = self.dest_combo.findData(candidate)
                if index >= 0:
                    return index
        return 0

    def _load_settings(self) -> None:
        store = self._settings()
        legacy = self._legacy_settings()
        w = _to_float(self._stored(store, legacy, "page/width", 58.0), 58.0)
        h = _to_float(self._stored(store, legacy, "page/height", 40.0), 40.0)
        w = min(5000.0, max(1.0, w))
        h = min(5000.0, max(1.0, h))
        margin = min(500.0, max(0.0, _to_float(self._stored(store, legacy, "page/margin", 0.0), 0.0)))
        dpi = min(1200, max(72, _to_int(self._stored(store, legacy, "page/dpi", 300), 300)))
        scale = str(self._stored(store, legacy, "page/scale", core.SCALE_FIT))
        if scale not in core.SCALE_MODES:
            scale = core.SCALE_FIT
        last_dir = str(self._stored(store, legacy, "output/last_dir", "") or "")
        if not last_dir or not os.path.isdir(last_dir):
            last_dir = core.default_output_dir()
        last_dest = str(self._stored(store, legacy, "output/last_destination", core.DEST_PDF)
                        or core.DEST_PDF)
        last_printer = str(self._stored(store, legacy, "output/last_printer", "") or "")

        self._last_dir = last_dir
        self._syncing = True
        try:
            self._set_size_values(w, h)
            self.margin_spin.setValue(margin)
            self.dpi_spin.setValue(dpi)
            self.scale_combo.setCurrentIndex(max(0, self.scale_combo.findData(scale)))
            self.dest_combo.setCurrentIndex(self._select_initial_destination(last_dest, last_printer))
        finally:
            self._syncing = False
        self._auto_path = os.path.join(
            last_dir, core.suggested_filename(self._doc_filename, self._doc_title, w, h)
        )
        self._show_path(self._auto_path)

    def _show_path(self, path: str) -> None:
        """Put a path into the edit box and show its beginning, not the tail."""
        self.path_edit.setText(path)
        self.path_edit.setCursorPosition(0)

    def _save_settings(self, destination: str, w: float, h: float, margin: float,
                       dpi: int, scale: str, last_dir: str) -> None:
        try:
            store = self._settings()
            store.setValue("page/width", float(w))
            store.setValue("page/height", float(h))
            store.setValue("page/margin", float(margin))
            store.setValue("page/dpi", int(dpi))
            store.setValue("page/scale", str(scale))
            store.setValue("output/last_destination", str(destination))
            if destination != core.DEST_PDF:
                store.setValue("output/last_printer", str(destination))
            if last_dir:
                store.setValue("output/last_dir", last_dir)
            store.sync()
        except Exception:
            pass

    # ------------------------------------------------------------ helpers
    def _find_preset(self, w: float, h: float) -> int:
        for index, (_title, pw, ph) in enumerate(core.PRESETS):
            if pw is not None and abs(pw - w) < 0.005 and abs(ph - h) < 0.005:
                return index
        return core.CUSTOM_PRESET_INDEX

    def _set_size_values(self, w: float, h: float) -> None:
        self.width_spin.setValue(w)
        self.height_spin.setValue(h)
        preset = self._find_preset(self.width_spin.value(), self.height_spin.value())
        self.preset_combo.setCurrentIndex(preset)
        custom = preset == core.CUSTOM_PRESET_INDEX
        self.width_spin.setEnabled(custom)
        self.height_spin.setEnabled(custom)

    def _destination(self) -> str:
        data = self.dest_combo.currentData()
        return core.DEST_PDF if data == core.DEST_PDF else core.DEST_PRINTER

    def _printer_name(self) -> str:
        data = self.dest_combo.currentData()
        return "" if data == core.DEST_PDF else str(data or "")

    def _update_auto_path(self, w: float, h: float) -> None:
        current = self.path_edit.text().strip()
        if not current or current == self._auto_path:
            folder = os.path.dirname(self._auto_path) if self._auto_path else self._last_dir
            self._auto_path = os.path.join(
                folder, core.suggested_filename(self._doc_filename, self._doc_title, w, h)
            )
            self._show_path(self._auto_path)

    # ------------------------------------------------------------- handlers
    def _on_document_changed(self, index: int) -> None:
        if self._syncing or index < 0 or index >= len(self._documents):
            return
        entry = self._documents[index]
        image = entry.get("image")
        if image is None and entry.get("provider") is not None:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                image = entry["provider"]()
            except Exception as exc:
                QMessageBox.warning(
                    self, PLUGIN_NAME,
                    "Could not read the selected image:\n%s" % exc
                )
                image = None
            finally:
                QApplication.restoreOverrideCursor()
            entry["image"] = image
        self._current_doc_index = index
        self._source = image
        self._doc_title = entry.get("title") or "Krita document"
        self._doc_filename = entry.get("filename") or ""
        if self._auto_path:
            folder = os.path.dirname(self._auto_path) or self._last_dir
            old_auto = self._auto_path
            w, h = self.width_spin.value(), self.height_spin.value()
            self._auto_path = os.path.join(
                folder, core.suggested_filename(self._doc_filename, self._doc_title, w, h)
            )
            current = self.path_edit.text().strip()
            if not current or current == old_auto:
                self._show_path(self._auto_path)
        self._update_info()

    def _on_preset_changed(self, _index: int) -> None:
        if self._syncing:
            return
        _title, w, h = core.PRESETS[self.preset_combo.currentIndex()]
        if w is None:
            self.width_spin.setEnabled(True)
            self.height_spin.setEnabled(True)
            self.width_spin.setFocus()
            self.width_spin.selectAll()
        else:
            self._syncing = True
            try:
                self.width_spin.setValue(w)
                self.height_spin.setValue(h)
            finally:
                self._syncing = False
            self.width_spin.setEnabled(False)
            self.height_spin.setEnabled(False)
            self._on_size_changed()

    def _on_size_changed(self, *_args) -> None:
        if self._syncing:
            return
        w, h = self.width_spin.value(), self.height_spin.value()
        self._update_auto_path(w, h)
        self._update_info()

    def _on_swap(self) -> None:
        if self._syncing:
            return
        w, h = self.height_spin.value(), self.width_spin.value()
        self._syncing = True
        try:
            self.width_spin.setValue(w)
            self.height_spin.setValue(h)
            self.preset_combo.setCurrentIndex(self._find_preset(w, h))
        finally:
            self._syncing = False
        custom = self.preset_combo.currentIndex() == core.CUSTOM_PRESET_INDEX
        self.width_spin.setEnabled(custom)
        self.height_spin.setEnabled(custom)
        self._update_auto_path(w, h)
        self._update_info()

    def _update_state(self, *_args) -> None:
        is_pdf = self._destination() == core.DEST_PDF
        self.path_edit.setEnabled(is_pdf)
        self.browse_button.setEnabled(is_pdf)
        self.dpi_spin.setEnabled(is_pdf)
        self.ok_button.setText("Save PDF" if is_pdf else "Print")
        self._update_info()

    def _update_info(self, *_args) -> None:
        w, h = self.width_spin.value(), self.height_spin.value()
        margin = self.margin_spin.value()
        dpi = self.dpi_spin.value()
        parts = []
        if self._source is not None and not self._source.isNull():
            parts.append("Document: %d x %d px." % (self._source.width(), self._source.height()))
        else:
            parts.append("No image is selected.")
        try:
            core.validate_page(w, h, margin)
            if self._destination() == core.DEST_PDF:
                pw, ph = core.page_pixel_size(w, h, dpi)
                if pw * ph > core.MAX_PAGE_PIXELS:
                    parts.append(
                        "Page %s x %s mm at %d dpi has too many pixels (%d x %d); "
                        "reduce DPI." % (core.fmt_mm(w), core.fmt_mm(h), dpi, pw, ph)
                    )
                else:
                    margin_txt = "" if margin <= 0 else ", margins %s mm" % core.fmt_mm(margin)
                    parts.append(
                        "Page: %s x %s mm -> %d x %d px at %d dpi%s."
                        % (core.fmt_mm(w), core.fmt_mm(h), pw, ph, dpi, margin_txt)
                    )
            else:
                printer = self._printer_name()
                margin_txt = "" if margin <= 0 else ", margins %s mm" % core.fmt_mm(margin)
                parts.append(
                    'Print to printer "%s": page %s x %s mm%s.'
                    % (printer, core.fmt_mm(w), core.fmt_mm(h), margin_txt)
                )
                hint = core.printer_size_hint(printer, w, h)
                if hint:
                    parts.append(hint)
        except ValueError as exc:
            parts.append("Error: %s" % exc)
        self.info_label.setText("\n".join(parts))

    def _browse(self) -> None:
        current = self.path_edit.text().strip() or self._auto_path
        start_dir = os.path.dirname(current) if current else self._last_dir
        if not os.path.isdir(start_dir):
            start_dir = self._last_dir
        start_name = os.path.basename(current) if current else ""
        start = os.path.join(start_dir, start_name) if start_name else start_dir
        path, _selected_filter = QFileDialog.getSaveFileName(
            self, "Save PDF", start, "PDF files (*.pdf);;All files (*)"
        )
        if path:
            if not path.lower().endswith(".pdf"):
                path += ".pdf"
            self._show_path(os.path.abspath(path))

    def _on_accept(self) -> None:
        if self._source is None or self._source.isNull():
            QMessageBox.warning(self, PLUGIN_NAME, "No image is selected for printing.")
            return
        w, h = float(self.width_spin.value()), float(self.height_spin.value())
        margin = float(self.margin_spin.value())
        dpi = int(self.dpi_spin.value())
        scale = str(self.scale_combo.currentData())
        try:
            core.validate_page(w, h, margin)
        except ValueError as exc:
            QMessageBox.warning(self, PLUGIN_NAME, str(exc))
            return
        dest = self._destination()
        path = ""
        printer = ""
        if dest == core.DEST_PDF:
            path = self.path_edit.text().strip().strip('"')
            if not path:
                QMessageBox.warning(self, PLUGIN_NAME, "Specify a path for the PDF file.")
                return
            path = os.path.abspath(os.path.expanduser(path))
            if not path.lower().endswith(".pdf"):
                path += ".pdf"
            if os.path.isdir(path):
                QMessageBox.warning(
                    self, PLUGIN_NAME,
                    "The path is a directory, not a PDF file. Enter a file name."
                )
                return
            pw, ph = core.page_pixel_size(w, h, dpi)
            if pw * ph > core.MAX_PAGE_PIXELS:
                QMessageBox.warning(
                    self, PLUGIN_NAME,
                    "Resolution is too high: %d x %d px at %d dpi.\n"
                    "Reduce DPI or page size." % (pw, ph, dpi)
                )
                return
            if os.path.exists(path):
                reply = QMessageBox.question(
                    self, PLUGIN_NAME,
                    "File already exists:\n%s\n\nReplace it?" % path,
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if reply != QMessageBox.StandardButton.Yes:
                    return
            self._show_path(path)
            self._last_dir = os.path.dirname(path) or self._last_dir
        else:
            printer = self._printer_name()
            if not printer:
                QMessageBox.warning(self, PLUGIN_NAME, "No printer selected.")
                return

        self._save_settings(str(self.dest_combo.currentData()), w, h, margin, dpi, scale, self._last_dir)
        self._job = core.PrintJob(
            destination=dest,
            path=path,
            printer_name=printer,
            page_w_mm=w,
            page_h_mm=h,
            dpi=dpi,
            margin_mm=margin,
            scale_mode=scale,
            title=self._doc_title,
        )
        self.accept()

    # --------------------------------------------------------------- result
    def job(self) -> core.PrintJob | None:
        return self._job

    def source_image(self) -> QImage | None:
        return self._source
