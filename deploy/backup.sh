#!/usr/bin/env bash
# Runs as user oikko, every night and before each deployment. Keeps 14 days.
set -euo pipefail
umask 077
folder=/var/backups/oikko
file=$folder/oikko-$(date -u +%Y-%m-%dT%H%M%S).dump
pg_dump -h /var/run/postgresql -n oikko -Fc oikkoai > "$file.part"
pg_restore -l "$file.part" > /dev/null  # readable from start to end?
mv "$file.part" "$file"
find $folder \( -name 'oikko-*.dump' -mtime +14 -o -name '*.part' -mtime +1 \) -delete
echo "backup written: $file ($(stat -c %s "$file") bytes)"
