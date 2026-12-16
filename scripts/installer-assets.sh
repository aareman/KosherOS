#!/usr/bin/env bash
# Never clobber release assets. A retry can reuse a checked, signed file.
set -euo pipefail
identity="https://github.com/$GITHUB_REPOSITORY/.github/workflows/release-stable.yml@refs/heads/master"
gh release view "$VERSION_TAG" --json assets,body > release.json
mkdir previous
exists() {
    jq -e --arg name "$1" 'any(.assets[]; .name == $name)' release.json >/dev/null
}
for name in SHA256SUMS SHA256SUMS.bundle installer.json; do
    if exists "$name"; then
        gh release download "$VERSION_TAG" --pattern "$name" --dir previous
        if [[ "$name" == SHA256SUMS.bundle ]]; then
            cp "previous/$name" "$name"
        else
            cmp "previous/$name" "$name"
        fi
    fi
done
if ! exists SHA256SUMS.bundle; then
    cosign sign-blob --yes --bundle SHA256SUMS.bundle SHA256SUMS
fi
cosign verify-blob --bundle SHA256SUMS.bundle --certificate-identity "$identity" \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com SHA256SUMS
for name in SHA256SUMS SHA256SUMS.bundle installer.json; do
    if ! exists "$name"; then
        gh release upload "$VERSION_TAG" "$name"
        gh release download "$VERSION_TAG" --pattern "$name" --dir previous
        cmp "previous/$name" "$name"
    fi
done
jq -r '.body // ""' release.json > notes.md
if ! grep -Fq '<!-- stable-installer -->' notes.md; then
    bytes=$(jq -r .bytes installer.json)
    # Allow space for drives marketed with decimal capacity.
    gb=$(( (bytes + 999999999) / 1000000000 + 1 ))
    {
        echo
        echo '<!-- stable-installer -->'
        echo "### [Download the x86_64 installer]($(jq -r .url installer.json))"
        echo
        echo "The ISO is $bytes bytes. Use a USB drive of at least $gb GB."
        echo
        printf 'SHA-256: %s\n\n' "$(jq -r .sha256 installer.json)"
        echo 'Verify SHA256SUMS and SHA256SUMS.bundle from the assets below before writing the USB.'
        echo
        echo "**Promoted to the stable channel on $(date -u +%Y-%m-%d).**"
    } >> notes.md
fi
