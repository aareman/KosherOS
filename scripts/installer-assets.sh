#!/usr/bin/env bash
# Never clobber release assets. A retry can reuse a checked, signed file.
set -euo pipefail
identity="https://github.com/$GITHUB_REPOSITORY/.github/workflows/release-stable.yml@refs/heads/master"
release_tag=$VERSION_TAG
if [[ ${INSTALLER_CHANNEL:-stable} == edge ]]; then
    release_tag="edge-$VERSION_TAG"
    if ! gh release view "$release_tag" --json assets,body,isPrerelease,isDraft > release.json; then
        target=$(gh api "repos/$GITHUB_REPOSITORY/commits/$VERSION_TAG" --jq .sha)
        [[ "$target" =~ ^[0-9a-f]{40}$ ]]
        gh release create "$release_tag" --target "$target" --prerelease --latest=false --draft \
            --title "POM OS Edge ${VERSION_TAG#v}" --notes "Testing build for spare computers."
        gh release view "$release_tag" --json assets,body,isPrerelease,isDraft > release.json
    fi
    jq -e '.isPrerelease' release.json >/dev/null
else
    gh release view "$release_tag" --json assets,body > release.json
fi
mkdir previous
exists() {
    jq -e --arg name "$1" 'any(.assets[]; .name == $name)' release.json >/dev/null
}
for name in SHA256SUMS SHA256SUMS.bundle installer.json; do
    if exists "$name"; then
        gh release download "$release_tag" --pattern "$name" --dir previous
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
        gh release upload "$release_tag" "$name"
        gh release download "$release_tag" --pattern "$name" --dir previous
        cmp "previous/$name" "$name"
    fi
done
if [[ ${INSTALLER_CHANNEL:-stable} == edge ]]; then
    if jq -e '.isDraft' release.json >/dev/null; then
        {
            cat edge-notes.md
            echo
            echo "<!-- edge-installer -->"
            echo "This installer follows Edge updates. Use a spare computer and back up your files first."
            echo
            echo "### [Download the Edge x86_64 ISO]($(jq -r .url installer.json))"
            echo
            echo "Size: $(jq -r .bytes installer.json) bytes"
            echo
            echo "SHA-256: $(jq -r .sha256 installer.json)"
            echo
            echo "Verify SHA256SUMS and SHA256SUMS.bundle before installation. See https://pom-os.com/install/."
        } > notes.md
        gh release edit "$release_tag" --draft=false --prerelease --latest=false --notes-file notes.md
    fi
    gh release view "$release_tag" --json isDraft,isPrerelease --jq '.isPrerelease and (.isDraft | not)' | grep -qx true
    exit 0
fi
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
