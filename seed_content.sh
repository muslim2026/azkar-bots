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

# One-time replacement of the chats file with the file the owner supplied (Dec 2, 2026).
# Runs only when the CHATS_SEED_B64 variable is set and the marker file is absent; the previous file is kept first.
MARK=/data/.chats-seed-20261202.done
if [ -n "${CHATS_SEED_B64:-}" ] && [ ! -f "$MARK" ]; then
  python - <<'PY'
import base64, json, os, shutil, time
dst = "/data/chats_data.json"
new_raw = base64.b64decode(os.environ["CHATS_SEED_B64"])
new = json.loads(new_raw)["chats"]
old = {}
if os.path.exists(dst):
    try:
        old = json.load(open(dst, encoding="utf-8")).get("chats", {})
    except Exception as exc:
        print("chats-seed: old file unreadable:", type(exc).__name__)
    shutil.copy2(dst, "/data/chats_data.pre-userfile-20261202.bak")
tmp = dst + ".tmp"
open(tmp, "wb").write(new_raw)
os.replace(tmp, dst)
print("chats-seed: before=%d after=%d only_in_old=%d only_in_new=%d" % (
    len(old), len(new), len(set(old) - set(new)), len(set(new) - set(old))))
open("/data/.chats-seed-20261202.done", "w").write(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
PY
else
  echo "chats-seed: skipped"
fi
exec python azkar_bot10.py
