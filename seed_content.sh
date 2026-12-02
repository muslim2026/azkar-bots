#!/bin/sh
# Seeds /data/azkar_daily_content.json from the image copy.
# Copies when the volume file is missing, or when the image carries a newer
# content_version. Never touches other /data files (registrations, owner
# settings, backups). Backs up the old content file before replacing it.
set -eu
SRC=/app/azkar_daily_content.json
DST=/data/azkar_daily_content.json
ver() { grep -o '"content_version": *[0-9]*' "$1" 2>/dev/null | grep -o '[0-9]*' | head -1 || true; }
src_ver=$(ver "$SRC"); src_ver=${src_ver:-0}
if [ ! -f "$DST" ]; then
  cp "$SRC" "$DST"
  echo "content-seed: copied, file was missing (v$src_ver)"
else
  dst_ver=$(ver "$DST"); dst_ver=${dst_ver:-0}
  if [ "$src_ver" -gt "$dst_ver" ]; then
    cp "$DST" "/data/azkar_daily_content.pre-v${src_ver}.bak" || true
    cp "$SRC" "$DST"
    echo "content-seed: updated v$dst_ver -> v$src_ver"
  else
    echo "content-seed: file already present (v$dst_ver)"
  fi
fi
grep -o '"approved": *[a-z]*' "$DST" | head -1
exec python azkar_bot6.py
