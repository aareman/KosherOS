import React from 'react';
import {AbsoluteFill, Sequence, useVideoConfig} from 'remotion';
import {
  Backdrop,
  Body,
  EndCard,
  FeatureChip,
  FootageSlot,
  Heading,
  Kicker,
  Reveal,
  Scene,
} from '../components';
import {colors} from '../theme';

const chapters = [
  {kicker: '01 · Filtering', title: 'It reads the page', detail: 'Local HTTPS inspection, word lists, picture covering, video frames and YouTube limits. No account, no subscription.'},
  {kicker: '02 · Time limits', title: 'How long, and when', detail: 'A daily allowance and weekly schedule per account, with early warnings and no reset by restart.'},
  {kicker: '03 · Family admin', title: 'A page per person', detail: 'Groups the family names, requests answered in a click, protection health at a glance.'},
  {kicker: '04 · Store & search', title: 'Useful, not endless', detail: 'Approved apps from Flathub, local SearXNG search under the same policy, and an app store that updates itself.'},
  {kicker: '05 · Look', title: 'Each person’s desktop', detail: 'Classic GNOME, PaperWM tiling, or the Noctalia shell on niri, Hyprland or Umbriel.'},
  {kicker: '06 · Updates', title: 'A way forward and a way back', detail: 'Stable and Edge channels, app updates, rollback, and an immutable Fedora base.'},
];

/** Long-form feature walkthrough (~3:20): sting, chapter cards + capture slots, end card. */
export const FeatureFilm: React.FC = () => {
  const {height, width} = useVideoConfig();
  const portrait = height > width;
  const chapterFrames = 840;
  return (
    <AbsoluteFill>
      <Sequence from={0} durationInFrames={180}>
        <Backdrop tone="light" />
        <Scene>
          <Reveal>
            <Heading align="center">POM OS, shown properly.</Heading>
          </Reveal>
        </Scene>
      </Sequence>

      {chapters.map((c, i) => (
        <Sequence key={c.kicker} from={180 + i * chapterFrames} durationInFrames={chapterFrames}>
          <Backdrop tone={i % 2 === 0 ? 'dark' : 'light'} />
          <Scene tone={i % 2 === 0 ? 'dark' : 'light'}>
            <div
              style={{
                display: 'flex',
                flexDirection: portrait ? 'column' : 'row',
                gap: height * 0.04,
                alignItems: 'center',
                width: '100%',
              }}
            >
              <Reveal delay={4}>
                <FootageSlot label={c.kicker.split('· ')[1]} note="Chapter capture goes here" dark={i % 2 === 0} />
              </Reveal>
              <Reveal delay={18} style={{width: portrait ? '92%' : '38%'}}>
                <div style={{display: 'flex', flexDirection: 'column', gap: height * 0.022}}>
                  <Kicker tone={i % 2 === 0 ? 'dark' : 'light'}>{c.kicker}</Kicker>
                  <Heading tone={i % 2 === 0 ? 'dark' : 'light'} maxWidth="100%">
                    {c.title}
                  </Heading>
                  <Body tone={i % 2 === 0 ? 'dark' : 'light'}>{c.detail}</Body>
                  <FeatureChip index={String(i + 1)} title="Chapter marker" detail="Drop the recorded walkthrough into the adjacent slot." />
                </div>
              </Reveal>
            </div>
          </Scene>
        </Sequence>
      ))}

      <Sequence from={180 + chapters.length * chapterFrames} durationInFrames={300}>
        <Backdrop tone="light" />
        <EndCard cta="Version 1 is coming" />
      </Sequence>

      <AbsoluteFill
        style={{
          pointerEvents: 'none',
          alignItems: 'flex-end',
          justifyContent: 'flex-end',
          padding: height * 0.02,
          fontSize: height * 0.016,
          color: colors.plum,
          opacity: 0.45,
        }}
      >
        POM OS · feature film animatic
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
