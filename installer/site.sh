#!/bin/bash
# Fills the version, size and SHA-256 of a built setup file into the page: site.sh SETUP.exe OUTFOLDER
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); V=$(basename "$1" | grep -oE '[0-9]+\.[0-9]+\.[0-9]+'); B=$(stat -c %s "$1"); H=$(sha256sum "$1" | cut -d' ' -f1)
rm -rf "$2"; mkdir -p "$2"; cp "$HERE"/site/* "$2"/; rm "$2/index.template.html"
sed -e "s#@@VERSION@@#$V#g; s#@@SHA@@#${H^^}#g; s#@@SIZE_GB@@#$(python3 -c "print(f'{$B/1e9:.1f}')")#g; s#@@SIZE@@#$((B/1000000))#g" \
 -e "s#@@EXE@@#https://mink82381-lang.github.io/hesb-lens/HESB-Lens-Setup.exe#g" "$HERE/site/index.template.html" > "$2/index.html"
cp "$1" "$2/HESB-Lens-Setup.exe"
[ "$B" -lt 104857600 ] || { echo "GitHub takes no file over 100 MiB"; exit 1; }
grep -c @@ "$2/index.html" && exit 1 || echo "page ready: $V"
