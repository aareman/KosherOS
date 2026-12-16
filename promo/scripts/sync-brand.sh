#!/usr/bin/env bash
# Copy the live brand assets from ../branding into the Remotion public folder.
# Run after Astra63 lands updates on the POM OS branch.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
src="$here/../branding"
dst="$here/public/branding"
mkdir -p "$dst"
for f in pom.svg wordmark.svg logo.png wordmark.png; do
  if [[ -f "$src/$f" ]]; then
    cp "$src/$f" "$dst/$f"
  fi
done
echo "Synced brand assets from $src to $dst"
