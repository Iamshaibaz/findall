#!/bin/sh
# Turns PDF / Word / OpenDocument files into plain text so FindAll can search inside them.
case "$1" in
  *.pdf|*.PDF)
    txt=$(pdftotext -q "$1" - 2>/dev/null)
    # Enough real text? Then it is a normal PDF.
    if [ "$(printf '%s' "$txt" | tr -d '[:space:]' | wc -c)" -ge 20 ] || ! command -v tesseract >/dev/null 2>&1; then
      printf '%s\n' "$txt"; exit 0
    fi
    # Scanned PDF: read the pictures with OCR. The result is remembered, so this is slow only once per file.
    cache="${XDG_CACHE_HOME:-$HOME/.cache}/findall-ocr"; mkdir -p "$cache"
    key=$(printf '%s' "$1$(stat -c %Y-%s "$1")" | md5sum | cut -d' ' -f1)
    if [ ! -f "$cache/$key.txt" ]; then
      tmp=$(mktemp -d)
      pdftoppm -r 200 -l 50 -gray "$1" "$tmp/p" 2>/dev/null
      for img in "$tmp"/p*; do tesseract "$img" - -l eng 2>/dev/null; done > "$cache/$key.part"
      mv "$cache/$key.part" "$cache/$key.txt"; rm -rf "$tmp"
    fi
    cat "$cache/$key.txt" ;;
  *.docx|*.DOCX) unzip -p "$1" word/document.xml 2>/dev/null | sed -e 's/<\/w:p>/\n/g' -e 's/<[^>]*>//g' ;;
  *.odt|*.ODT) unzip -p "$1" content.xml 2>/dev/null | sed -e 's/<\/text:p>/\n/g' -e 's/<[^>]*>//g' ;;
  *) exec cat "$1" ;;
esac
