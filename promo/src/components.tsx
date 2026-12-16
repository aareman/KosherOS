import React from 'react';
import {
  AbsoluteFill,
  Img,
  interpolate,
  spring,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from 'remotion';
import {brand, colors, fonts} from './theme';

/** Shared full-frame backdrop: warm cream, plum depth, slow seed specks. */
export const Backdrop: React.FC<{tone?: 'light' | 'dark'}> = ({tone = 'light'}) => {
  const frame = useCurrentFrame();
  const {width, height} = useVideoConfig();
  const specks = React.useMemo(
    () =>
      Array.from({length: 26}, (_, i) => ({
        x: ((i * 137.5) % 100) / 100,
        y: ((i * 71.3) % 100) / 100,
        r: 4 + (i % 5) * 2.5,
        speed: 0.2 + (i % 4) * 0.09,
        phase: i * 0.7,
      })),
    [],
  );

  const bg =
    tone === 'light'
      ? `radial-gradient(circle at 20% 18%, ${colors.creamBright} 0%, ${colors.cream} 42%, #f4d7c8 100%)`
      : `radial-gradient(circle at 78% 22%, #7a2445 0%, ${colors.plum} 38%, ${colors.plumDeep} 100%)`;

  return (
    <AbsoluteFill style={{background: bg, overflow: 'hidden'}}>
      {specks.map((s, i) => {
        const drift = ((s.y * height + frame * s.speed * 0.8) % (height + 80)) - 40;
        const wobble = Math.sin(frame * 0.02 + s.phase) * 14;
        return (
          <div
            key={i}
            style={{
              position: 'absolute',
              left: s.x * width + wobble,
              top: drift,
              width: s.r,
              height: s.r * 1.35,
              borderRadius: '50%',
              background: tone === 'light' ? colors.rubyBright : colors.cream,
              opacity: tone === 'light' ? 0.1 : 0.12,
            }}
          />
        );
      })}
    </AbsoluteFill>
  );
};

/** The mark plus optional wordmark, sized for either 16:9 or 9:16 frames. */
export const BrandLockup: React.FC<{
  progress: number;
  showWordmark?: boolean;
  showSecondary?: boolean;
  heightRatio?: number;
}> = ({progress, showWordmark = true, showSecondary = true, heightRatio = 0.42}) => {
  const {height, width} = useVideoConfig();
  const portrait = height > width;
  const markSize = height * (portrait ? heightRatio * 0.62 : heightRatio);
  const wordWidth = portrait ? width * 0.72 : height * heightRatio * 1.9;
  const scale = interpolate(progress, [0, 1], [0.86, 1]);
  return (
    <div
      style={{
        display: 'flex',
        flexDirection: portrait ? 'column' : 'row',
        alignItems: 'center',
        justifyContent: 'center',
        gap: portrait ? height * 0.03 : height * 0.045,
        transform: `scale(${scale})`,
        opacity: progress,
      }}
    >
      <Img
        src={staticFile('branding/pom.svg')}
        style={{height: markSize, width: 'auto', objectFit: 'contain'}}
      />
      {showWordmark ? (
        <div style={{display: 'flex', flexDirection: 'column', alignItems: portrait ? 'center' : 'flex-start'}}>
          <Img
            src={staticFile('branding/wordmark.svg')}
            style={{width: wordWidth, height: 'auto', objectFit: 'contain'}}
          />
          {showSecondary ? (
            <div
              style={{
                marginTop: height * 0.012,
                fontFamily: fonts.body,
                fontSize: height * 0.024,
                letterSpacing: '0.08em',
                textTransform: 'uppercase',
                color: colors.plum,
                opacity: 0.8,
              }}
            >
              {brand.secondary}
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
};

export const Kicker: React.FC<{children: React.ReactNode; tone?: 'light' | 'dark'}> = ({
  children,
  tone = 'light',
}) => {
  const {height} = useVideoConfig();
  return (
    <div
      style={{
        fontFamily: fonts.body,
        fontSize: height * 0.018,
        fontWeight: 700,
        letterSpacing: '0.2em',
        textTransform: 'uppercase',
        color: tone === 'light' ? colors.ruby : colors.cream,
        opacity: 0.9,
      }}
    >
      {children}
    </div>
  );
};

export const Heading: React.FC<{
  children: React.ReactNode;
  tone?: 'light' | 'dark';
  align?: 'left' | 'center';
  maxWidth?: string;
}> = ({children, tone = 'light', align = 'left', maxWidth = '80%'}) => {
  const {height} = useVideoConfig();
  return (
    <div
      style={{
        fontFamily: fonts.display,
        fontWeight: 700,
        fontSize: height * 0.082,
        lineHeight: 1.03,
        letterSpacing: '-0.02em',
        color: tone === 'light' ? colors.plumDeep : colors.creamBright,
        maxWidth,
        textAlign: align,
      }}
    >
      {children}
    </div>
  );
};

export const Body: React.FC<{
  children: React.ReactNode;
  tone?: 'light' | 'dark';
  align?: 'left' | 'center';
}> = ({children, tone = 'light', align = 'left'}) => {
  const {height} = useVideoConfig();
  return (
    <div
      style={{
        fontFamily: fonts.body,
        fontSize: height * 0.03,
        lineHeight: 1.42,
        color: tone === 'light' ? colors.ink : colors.cream,
        opacity: 0.88,
        textAlign: align,
      }}
    >
      {children}
    </div>
  );
};

/** Fade + slight rise for scene content. `duration` is in frames. */
export const Reveal: React.FC<{
  children: React.ReactNode;
  delay?: number;
  duration?: number;
  style?: React.CSSProperties;
}> = ({children, delay = 0, duration = 18, style}) => {
  const frame = useCurrentFrame();
  const {fps} = useVideoConfig();
  const enter = spring({frame: frame - delay, fps, config: {damping: 200}, durationInFrames: duration});
  return (
    <div
      style={{
        opacity: enter,
        transform: `translateY(${(1 - enter) * 26}px)`,
        ...style,
      }}
    >
      {children}
    </div>
  );
};

/** A labeled slot for a real screen recording, swapped in once captured. */
export const FootageSlot: React.FC<{
  label: string;
  note?: string;
  dark?: boolean;
}> = ({label, note = 'Video slot — drop a clean capture here', dark = false}) => {
  const {height, width} = useVideoConfig();
  const portrait = height > width;
  return (
    <div
      style={{
        width: portrait ? '86%' : '72%',
        aspectRatio: portrait ? '9 / 16' : '16 / 10',
        borderRadius: height * 0.024,
        border: `2px dashed ${dark ? 'rgba(255,241,223,0.4)' : 'rgba(96,39,63,0.35)'}`,
        background: dark ? 'rgba(255,241,223,0.08)' : 'rgba(255,255,255,0.45)',
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        justifyContent: 'center',
        gap: height * 0.012,
        boxShadow: '0 24px 60px rgba(78,20,43,0.16)',
      }}
    >
      <div
        style={{
          fontFamily: fonts.display,
          fontWeight: 700,
          fontSize: height * 0.045,
          color: dark ? colors.creamBright : colors.plumDeep,
        }}
      >
        {label}
      </div>
      <div
        style={{
          fontFamily: fonts.body,
          fontSize: height * 0.022,
          letterSpacing: '0.04em',
          color: dark ? colors.cream : colors.plum,
          opacity: 0.75,
        }}
      >
        {note}
      </div>
    </div>
  );
};

export const FeatureChip: React.FC<{index: string; title: string; detail: string}> = ({
  index,
  title,
  detail,
}) => {
  const {height} = useVideoConfig();
  return (
    <div
      style={{
        display: 'flex',
        gap: height * 0.02,
        alignItems: 'flex-start',
        padding: height * 0.024,
        borderRadius: height * 0.018,
        background: 'rgba(255,255,255,0.55)',
        border: `1px solid rgba(96,39,63,0.14)`,
      }}
    >
      <div
        style={{
          flexShrink: 0,
          width: height * 0.052,
          height: height * 0.062,
          borderRadius: '50% 50% 46% 46%',
          background: `linear-gradient(160deg, ${colors.rubyBright}, ${colors.rubyDeep})`,
          color: colors.cream,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          fontFamily: fonts.display,
          fontWeight: 700,
          fontSize: height * 0.028,
        }}
      >
        {index}
      </div>
      <div style={{display: 'flex', flexDirection: 'column', gap: height * 0.006}}>
        <div
          style={{
            fontFamily: fonts.display,
            fontWeight: 700,
            fontSize: height * 0.034,
            color: colors.plumDeep,
          }}
        >
          {title}
        </div>
        <div
          style={{
            fontFamily: fonts.body,
            fontSize: height * 0.024,
            lineHeight: 1.35,
            color: colors.ink,
            opacity: 0.82,
          }}
        >
          {detail}
        </div>
      </div>
    </div>
  );
};

export const EndCard: React.FC<{cta?: string}> = ({cta = 'Coming soon'}) => {
  const {height, width} = useVideoConfig();
  const portrait = height > width;
  return (
    <AbsoluteFill
      style={{
        alignItems: 'center',
        justifyContent: 'center',
        gap: height * 0.03,
        padding: height * 0.06,
      }}
    >
      <BrandLockup progress={1} heightRatio={portrait ? 0.28 : 0.36} />
      <div
        style={{
          fontFamily: fonts.body,
          fontSize: height * 0.03,
          fontWeight: 700,
          letterSpacing: '0.06em',
          color: colors.ruby,
          textTransform: 'uppercase',
        }}
      >
        {cta}
      </div>
      <div
        style={{
          fontFamily: fonts.body,
          fontSize: height * 0.022,
          color: colors.plum,
          opacity: 0.75,
        }}
      >
        {brand.url}
      </div>
    </AbsoluteFill>
  );
};

/** Simple centered scene wrapper with padding for both orientations. */
export const Scene: React.FC<{
  children: React.ReactNode;
  tone?: 'light' | 'dark';
  align?: 'center' | 'left';
}> = ({children, tone = 'light', align = 'center'}) => {
  const {height, width} = useVideoConfig();
  const portrait = height > width;
  return (
    <AbsoluteFill
      style={{
        padding: height * (portrait ? 0.07 : 0.06),
        paddingTop: height * (portrait ? 0.1 : 0.08),
        paddingBottom: height * (portrait ? 0.1 : 0.08),
        alignItems: align === 'center' ? 'center' : 'flex-start',
        justifyContent: 'center',
        gap: height * 0.022,
        color: tone === 'light' ? colors.ink : colors.cream,
      }}
    >
      {children}
    </AbsoluteFill>
  );
};
