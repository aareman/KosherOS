import React from 'react';
import {AbsoluteFill, Sequence, useVideoConfig} from 'remotion';
import {Backdrop, Body, EndCard, FeatureChip, FootageSlot, Heading, Kicker, Reveal, Scene} from '../components';
import {colors} from '../theme';

export type UpdateDropProps = {
  version: string;
  title: string;
  items: string[];
  cta: string;
};

/** Reusable 30-second feature-drop template; defaults show one example. */
export const UpdateDrop: React.FC<UpdateDropProps> = ({
  version,
  title,
  items,
  cta,
}) => {
  const {height} = useVideoConfig();
  return (
    <AbsoluteFill>
      <Sequence from={0} durationInFrames={150}>
        <Backdrop tone="dark" />
        <Scene tone="dark">
          <Reveal>
            <Kicker tone="dark">{version}</Kicker>
          </Reveal>
          <Reveal delay={10}>
            <Heading tone="dark" align="center">{title}</Heading>
          </Reveal>
        </Scene>
      </Sequence>

      <Sequence from={150} durationInFrames={540}>
        <Backdrop tone="light" />
        <Scene>
          <div style={{display: 'flex', flexDirection: 'column', gap: height * 0.022, width: '78%'}}>
            <Reveal>
              <FootageSlot label="New in this update" note="30-second clip of the feature" />
            </Reveal>
            {items.slice(0, 3).map((item, i) => (
              <Reveal key={item} delay={18 + i * 12}>
                <FeatureChip index={String(i + 1)} title={item.split(' — ')[0]} detail={item.split(' — ')[1] ?? ''} />
              </Reveal>
            ))}
          </div>
        </Scene>
      </Sequence>

      <Sequence from={690} durationInFrames={210}>
        <Backdrop tone="light" />
        <EndCard cta={cta} />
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
        POM OS · update drop
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
