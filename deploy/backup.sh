#!/bin/sh
# Every night at 02:00 UTC: one compressed dump, kept for 14 days.
set -eu
while true; do
  now=$(date -u +%s)
  sleep $(( (86400 + 7200 - now % 86400) % 86400 + 1 ))
  file="/backups/oikko-$(date -u +%Y-%m-%d).dump"
  if pg_dump -h db -U oikko -Fc oikko > "$file.part" && pg_restore -l "$file.part" > /dev/null; then
    mv "$file.part" "$file"
    echo "backup written: $file"
    find /backups -name 'oikko-*.dump' -mtime +14 -delete
  else
    echo "BACKUP FAILED" >&2
  fi
done
