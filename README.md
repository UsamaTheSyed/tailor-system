# Tailor Desk / درزی ڈیسک

Single-shop offline tailoring software for a Windows computer. Uses Python 3.11+ and its built-in SQLite database; no pip/npm dependencies, online fonts or cloud account.

## Start

Double-click **Start Tailor Desk.cmd**. Keep its console open while working. The application opens at http://127.0.0.1:8765 in your browser. Close the console or press Ctrl+C to stop. If Python is not available, install Python 3 and enable its PATH option first.

## Everyday use

1. Open Settings and fill shop details, measurement fields and thermal printer width (58 or 80 mm).
2. Add a customer with name, phone and measurements. The system generates a unique C-0001 style ID. Custom measurements can be added per customer. Put separate Gents/Ladies or garment prefixes on field names when keeping several sets of measurements.
3. Create an order, choose the customer, received/delivery dates, and add each suit with its cloth metres, rate, design options, instructions and optional photo. Record any advance. Each order saves a snapshot of the customer's measurements.
4. Update each suit through received, cutting, stitching, ready and collected. Collected suits have their own actual pickup date, so partial pickups work.
5. Add instalment payments from the order screen. The app prevents payments exceeding the balance.
6. Print the bilingual invoice. Choose your installed thermal printer and matching paper, use 100% scale and disable browser headers/footers. Physical printer alignment must be checked with your printer.
7. WhatsApp opens an invoice text message for review and sending. This step requires internet and WhatsApp; it does not automatically send messages or attach a PDF.

The interface switches between English and Urdu. New customer measurement fields use the configured unit; name custom fields with their unit when different. Numeric measurement values are not automatically converted.

## Data and backups

All records and embedded design photos are in `data/tailor.sqlite3`. Settings → Download backup creates a consistent full database copy. Keep regular copies on a separate USB drive. To restore, stop the app, run **Restore Backup.cmd**, select the backup and type RESTORE. It validates the file and preserves the existing database as `data/before-restore-....sqlite3` before replacement.

This version is for one trusted local computer. It binds only to localhost, has no cloud sync or staff login, and does not require internet for daily operation. Protect computer access because customer data is stored locally. Existing orders retain their measurements; customer names/phone numbers reflect the current customer record. Orders and payment entries cannot be deleted or financially edited in this version.

## Checks

Run `python -m unittest discover -s tests -v` and `node --check static/app.js`. Tests use temporary databases, never shop records.
