import React from 'react';
import {
  AbsoluteFill,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from 'remotion';
import {Backdrop, BrandLockup} from '../components';
import {brand, colors, fonts} from '../theme';

/**
 * 6-second reusable brand sting: pomegranate mark settles, wordmark follows,
 * tagline and "Powered by Fedora" resolve. Used as intro/outro everywhere.
 */
export const BrandSting: React.FC = () => {
  const frame = useCurrentFrame();
  const {fps, height} = useVideoConfig();

  const markIn = spring({frame, fps, config: {damping: 18, stiffness: 90}});
  const wipe = interpolate(frame, [0, 26], [0, 1], {extrapolateRight: 'clamp'});
  const lockup = interpolate(frame, [38, 76], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const tail = interpolate(frame, [86, 122], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const fadeOut = interpolate(frame, [158, 179], [1, 0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  return (
    <AbsoluteFill style={{opacity: fadeOut}}>
      <Backdrop tone="light" />
      <AbsoluteFill
        style={{
          alignItems: 'center',
          justifyContent: 'center',
          gap: height * 0.035,
        }}
      >
        <div
          style={{
            transform: `scale(${0.92 + markIn * 0.08})`,
            opacity: markIn,
          }}
        >
          <BrandLockup progress={lockup} heightRatio={0.42} />
        </div>
        <div
          style={{
            width: `${wipe * 34}%`,
            height: 3,
            borderRadius: 2,
            background: `linear-gradient(90deg, ${colors.ruby}, ${colors.rubyBright})`,
          }}
        />
        <div
          style={{
            fontFamily: fonts.body,
            fontSize: height * 0.028,
            letterSpacing: '0.04em',
            color: colors.plum,
            opacity: tail * 0.85,
            transform: `translateY(${(1 - tail) * 14}px)`,
            maxWidth: '68%',
            textAlign: 'center',
          }}
        >
          {brand.tagline}
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
