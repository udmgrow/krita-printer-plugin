# Krita Printer Plugin 1.2

A Python plugin for Krita 6 that prints **any image opened in Krita** to a PDF file
with an arbitrary page size (for example a 58 x 40 mm Ozon label) or sends it to a
printer, such as a Windows label or laser printer.

Formerly known as "Print to PDF".

## Installation

1. Download `krita_printer_plugin-1.2.zip` from the
   [Releases page](https://github.com/udmgrow/krita-printer-plugin/releases/latest)
   or take `dist/krita_printer_plugin-1.2.zip` from this repository.
2. In Krita open **Tools -> Scripts -> Import Python Plugin from File...**.
3. Select `krita_printer_plugin-1.2.zip`.
4. Answer **Yes** to **Enable plugins now? (Requires restart)**. If you answer No,
   enable **Krita Printer Plugin** later in **Settings -> Configure Krita ->
   Python Plugin Manager**.
5. Restart Krita (save unsaved documents first).
6. The menu item **Tools -> Scripts -> Krita Printer Plugin...** appears.

To uninstall, close Krita, delete
`%APPDATA%\krita\pykrita\krita_printer_plugin` and
`%APPDATA%\krita\pykrita\krita_printer_plugin.desktop`, and remove the
`enable_krita_printer_plugin=true` line from the `[python]` section of
`%LOCALAPPDATA%\kritarc`.

## Features

- **Works with every image opened in Krita.** When several documents are open, the
  dialog shows an **Image** section with a **Document** selector listing all of
  them; the active document is preselected (with a single open document the
  section is hidden). Grayscale, indexed, 16-bit and floating-point images are
  converted automatically to 8-bit ARGB so they can be printed or exported to
  PDF.
- **Destination:** a PDF file or any installed printer. The last destination is
  remembered; when a printer was used last, that exact printer is preselected next
  time. If it is no longer available, the plugin falls back to the last printer or
  the system default printer.
- **Page size:** built-in presets (58 x 40 mm Ozon label, 40 x 58 mm, A4, A4
  landscape, A5, A6, 10 x 15 cm photo) or a custom size in millimetres (the
  **Swap** button exchanges width and height).
- **Scale:** fit with preserved proportions, fill with cropping, or stretch to the
  page. For a printer, "fit" on an unsupported page size means printing at actual
  size (1:1), not stretching to the whole sheet.
- **Margins:** 0-500 mm; the page background is white (transparent images blend
  onto white paper).
- **PDF resolution:** 72-1200 dpi (default 300; a 58 x 40 mm page at 300 dpi is
  685 x 472 px). For printer output the resolution comes from the driver.
- **Exact PDF page size:** the PDF is written directly with the exact MediaBox
  (58 x 40 mm = 164.4094 x 113.3858 pt) and lossless Flate compression.
- **Printer output:** if the driver supports the chosen page size (for example
  58 x 40 mm on a label printer), the page is printed as is. If the size is below
  the hardware minimum or otherwise unsupported (for example Brother HL-2030:
  minimum 3 x 5 in), the image is printed at actual size at the top edge of the
  default sheet, centred horizontally, instead of producing blank pages or
  stretching to the whole sheet. If the image does not fit the printable area it
  is scaled down with preserved proportions and stays top-centred. The dialog and
  the result message warn about this fallback.
- **Settings:** page size, margins, DPI, scale, last destination, last printer and
  last output folder are stored in `%APPDATA%\krita\krita_printer_plugin.ini`.
  Settings from the old "Print to PDF" plugin (`print_to_pdf.ini`) are imported on
  first use.
- **Default PDF name:** `<document name>_<width>x<height>mm.pdf` in the Downloads
  folder.

## Requirements

- Krita 6 with its bundled PyQt6 (tested with Krita 6.0.5 on Windows).
- Printer output uses Qt PrintSupport and the system print queue.

## Limitations

- Prints the visible projection (merged visible layers) of the selected document
  as one page. Layers, guides and animation frames are not printed separately.
- Only one image is printed per dialog run; to print another open image, run the
  menu item again and pick it in the **Image** list.

## Project layout

```
krita_printer_plugin.desktop    Krita plugin descriptor
krita_printer_plugin/           plugin package
    __init__.py                 entry point
    version.py                  plugin name and version (1.2)
    extension.py                Krita menu action and document handling
    print_dialog.py             settings dialog
    pdf_core.py                 PDF writer, page layout, printing
tests/                          headless test suite
build_zip.py                    builds dist/krita_printer_plugin-1.2.zip
```

## Build from source

```
python build_zip.py
```

Result: `dist/krita_printer_plugin-1.2.zip`.

Tests (need Qt DLLs from Krita and its `lib/site-packages`, see the test files):

```
set PATH=C:\Program Files\Krita\bin;%PATH%
set QT_QPA_PLATFORM_PLUGIN_PATH=C:\Program Files\Krita\bin\platforms
python tests\test_core.py
python tests\test_plugin_install.py
```

## License

GPL-3.0-or-later. See `LICENSE`.
