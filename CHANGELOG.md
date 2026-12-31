# Changelog

## 1.2

- Renamed the plugin from "Print to PDF" to "Krita Printer Plugin".
- All plugin text, comments, documentation and messages are now English only.
- Any image opened in Krita can be printed: the dialog lists all open documents
  (the active one is preselected), falls back to open documents when none is
  active, converts grayscale, indexed, 16-bit and float images to a printable
  format, and skips unreadable documents instead of failing the whole action.
- Version set to 1.2 (shown in the dialog title and stored in `version.py` and the
  desktop file).
- The destination combo now remembers the last used destination; after printing
  to a printer, that exact printer is selected by default on the next run. Old
  settings from "Print to PDF" (`print_to_pdf.ini`) are imported automatically.
- Added a ready-to-install zip package `dist/krita_printer_plugin-1.2.zip` with
  README, changelog and GPL-3.0 license for reinstallation and publishing on
  GitHub or Hugging Face.
- Reworked the print dialog layout: sections are grouped into separate boxes
  (Image, Output, Page); the document selector is created only for the Image
  group so a single open document no longer leaves a floating widget over the
  Destination row; long file names and paths no longer stretch or overlap the
  controls, and the file field shows the start of the path.
