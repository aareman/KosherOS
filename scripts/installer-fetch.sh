#!/usr/bin/env bash
# A promotion reuses the public file tested on hardware. Never rebuild it.
set -euo pipefail
[[ "$TESTED_SHA256" =~ ^[a-f0-9]{64}$ ]]
identity="https://github.com/$GITHUB_REPOSITORY/.github/workflows/release-stable.yml@refs/heads/master"
gh release download "$VERSION_TAG" --pattern SHA256SUMS --pattern SHA256SUMS.bundle
cosign verify-blob --bundle SHA256SUMS.bundle --certificate-identity "$identity" \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com SHA256SUMS
read -r hash name < SHA256SUMS
[[ "$name" =~ ^[A-Za-z0-9._-]+-x86_64\.iso$ ]]
[[ "$hash" == "$TESTED_SHA256" ]]
printf '%s  %s\n# %s %s\n' "$hash" "$name" "$VERSION_TAG" "$IMAGE_DIGEST" | cmp - SHA256SUMS
url="https://downloads.pom-os.com/releases/$VERSION_TAG/$hash/$name"
curl --fail --silent --show-error --retry 3 --output "media/$name" "$url"
(cd media && sha256sum -c ../SHA256SUMS)
