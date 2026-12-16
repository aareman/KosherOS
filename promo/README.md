# POM OS promotional video pipeline

This directory holds the code-driven promo pipeline for **POM OS Version 1**.
It runs in parallel with the app rewrite: brand tokens and footage slots are
swappable, so Astra63's final identity and Codex's UI changes drop in without
redoing the motion system.

## Contents

| Path | Purpose |
|---|---|
| `src/theme.ts` | Single source of truth for name, tagline, palette, fonts. Brand changes land here first. |
| `src/compositions/` | Remotion compositions: `BrandSting`, `Teaser`, `Short`, `FeatureFilm`, `UpdateDrop`. |
| `src/components.tsx` | Shared backdrop, lockup, headings, feature chips, footage slots, end card. |
| `public/branding/` | Copies of `branding/pom.svg`, wordmark and logo used by renders. Refresh with `sync-brand`. |
| `scripts/render-blender.py` | CPU Blender draft of the 3D pomegranate-seed hero loop (primitives, brand palette). |
| `scripts/sync-brand.sh` | Copies current brand assets from `../branding/`. |
| `assets/captures/` | Clean screen recordings to be dropped in once Codex reaches UI freeze. |
| `assets/blender/` | Blender PNG sequences. |
| `assets/audio/` | Music bed, voiceover, SFX and normalized mixdowns. |
| `assets/render/` | Working review renders (final exports go to `out/`). |

## Current deliverables and timing

| Composition | Length | Size | Notes |
|---|---|---|---|
| `BrandSting` | 0:06 | 1920×1080 | Reusable ident/intro/outro. |
| `Teaser-16x9` / `Teaser-9x16` | 0:27 | 1920×1080 / 1080×1920 | Animatic with footage slots. |
| `Short-16x9` | 1:00 | 1920×1080 | Problem → promise → five feature beats → end card. |
| `FeatureFilm-16x9` | ~3:04 | 1920×1080 | Six chapter placeholders; fill with real walkthroughs. |
| `UpdateDrop` | 0:30 | 1920×1080 | Template for feature/update drops; props live in `Root.tsx`. |

All compositions are animatics until real captures, final brand assets, and
locked copy are in. They use CSS/SVG only, so they render on CPU.

## Quickstart

```sh
cd promo
npm install
npm run typecheck
npm run studio          # preview in Remotion Studio
npm run render:sting    # -> out/brand-sting.mp4
npm run render:teaser   # -> out/teaser-16x9.mp4
```

Or with `just`:

```sh
just -f promo/Justfile install
just -f promo/Justfile sync-brand
just -f promo/Justfile render-sting
just -f promo/Justfile contact-sheet out/brand-sting.mp4 out/sting-sheet.png
just -f promo/Justfile blender-preview
```

## What is real vs placeholder

- **Real now:** brand lockup from `branding/pom.svg` + `wordmark.svg`, palette
  from the POM OS branch, scene timing, typography, end card, copy direction.
- **Placeholder:** every `FootageSlot` box (replace with `OffthreadVideo` /
  `Img` using clean captures), the 3D hero loop (draft `render-blender.py`),
  music/voiceover (no audio wired yet).

Note on Blender: the distro build here has no OpenImageDenoise, so the script
disables denoising and relies on samples. Use `--samples 64`+ for final output
or render through Baku/another Blender build with OIDN available.

## Capture checklist (for when Codex reaches UI freeze)

Record at 1920×1080 or 2560×1440, 30/60 fps, no cursor jitter, no real family
data or names. Preferred source is a throwaway VM or demo app (`just admin-demo`,
`just store-demo`, `just vm`). Needed clips:

1. Desktop / sign-in / wallpaper (5–8s)
2. Admin: family board and one person's page (10–15s)
3. Admin: Protection health (5–8s)
4. Filtering: blocked page + request answered (10–15s)
5. Time limits: schedule/allowance screen (5–8s)
6. Store: approved apps (5–8s)
7. Search: local filtered results (5–10s)
8. Look: desktop options (5–8s)
9. Updates: channel/rollback screen (5–8s)

## Working alongside Astra63 and Codex

- **Astra63:** update `branding/` on the POM OS branch; run `sync-brand`, then
  adjust `src/theme.ts` if names/colors/type change. Nothing else needs edits.
- **Codex:** changes live outside `promo/`; no overlapping files. Once UI is
  frozen, capture against the agreed commit and swap the slots.
- **OpenCode:** works only in `promo/`. Final renders happen after brand + UI
  freeze, from the same templates.

## Next steps

1. Approve the brand sting direction (timing, palette, type pairing).
2. Do a rough screen-capture pass to replace placeholder slots with raw clips.
3. Draft and record the short VO; license/commission one music bed.
4. Refine Blender hero in Baku/Blender once the flat animatic is approved.
5. Turn `UpdateDrop` props into a script that reads release notes for each drop.
