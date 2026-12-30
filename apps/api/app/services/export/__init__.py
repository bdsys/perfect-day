""" "Download my data" (row 159): everything that is a person's own, in files that other
programs can read. Design: docs/superpowers/specs/2026-12-30-data-export-design.md.

`contents.py` decides what is in it, `coverage.py` what isn't and why, `csv_files.py` writes
it as CSV, and `files.py` divides the photos over files that aren't too large.
"""
