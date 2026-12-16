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
import {brand, colors} from '../theme';

const features = [
  {
    title: 'Filtering that reads the page',
    detail: 'Local inspection blocks what matters, hides what should be hidden, and keeps the rest of the site.',
  },
  {
    title: 'Time limits: how long, and when',
    detail: 'Daily allowances and weekly schedules. Idle time does not count; a restart does not reset it.',
  },
  {
    title: 'A family admin app',
    detail: 'Set up each person, save groups, answer requests, and see whether protection is working.',
  },
  {
    title: 'Store, search and look',
    detail: 'Approved apps, local search that follows your settings, and a desktop each person can make their own.',
  },
  {
    title: 'Updates with a way back',
    detail: 'Stable or Edge channel, app updates, rollback, all on an immutable Fedora base.',
  },
];

/** 60-second launch short: problem, promise, five feature beats, end card. */
export const Short: React.FC = () => {
  const {height, width} = useVideoConfig();
  const portrait = height > width;
  return (
    <AbsoluteFill>
      <Sequence from={0} durationInFrames={150}>
        <Backdrop tone="dark" />
        <Scene tone="dark">
          <Reveal>
            <Kicker tone="dark">POM OS · Version 1</Kicker>
          </Reveal>
          <Reveal delay={10}>
            <Heading tone="dark" align="center" maxWidth={portrait ? '95%' : '80%'}>
              The family computer,
              <br />
              rebuilt.
            </Heading>
          </Reveal>
          <Reveal delay={24}>
            <Body tone="dark" align="center">{brand.tagline}</Body>
          </Reveal>
        </Scene>
      </Sequence>

      {features.map((f, i) => {
        const start = 150 + i * 270;
        return (
          <Sequence key={f.title} from={start} durationInFrames={270}>
            <Backdrop tone={i % 2 === 0 ? 'light' : 'dark'} />
            <Scene tone={i % 2 === 0 ? 'light' : 'dark'}>
              <div
                style={{
                  display: 'flex',
                  flexDirection: portrait ? 'column' : i % 2 === 0 ? 'row' : 'row-reverse',
                  gap: height * 0.04,
                  alignItems: 'center',
                  width: '100%',
                }}
              >
                <Reveal delay={4}>
                  <FootageSlot
                    label={f.title.split(':')[0]}
                    note="Clean capture goes here"
                    dark={i % 2 !== 0}
                  />
                </Reveal>
                <Reveal delay={16} style={{width: portrait ? '92%' : '36%'}}>
                  <div style={{display: 'flex', flexDirection: 'column', gap: height * 0.02}}>
                    <FeatureChip index={String(i + 1)} title={f.title} detail={f.detail} />
                  </div>
                </Reveal>
              </div>
            </Scene>
          </Sequence>
        );
      })}

      <Sequence from={1500} durationInFrames={300}>
        <Backdrop tone="light" />
        <EndCard cta="Version 1 is on the way" />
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
        POM OS · short animatic
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
