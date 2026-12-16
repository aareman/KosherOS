import React from 'react';
import {Composition} from 'remotion';
import {BrandSting} from './compositions/BrandSting';
import {Teaser} from './compositions/Teaser';
import {Short} from './compositions/Short';
import {FeatureFilm} from './compositions/FeatureFilm';
import {UpdateDrop} from './compositions/UpdateDrop';

const fullHd = {width: 1920, height: 1080};

export const RemotionRoot: React.FC = () => {
  return (
    <>
      <Composition
        id="BrandSting"
        component={BrandSting}
        durationInFrames={180}
        fps={30}
        {...fullHd}
      />
      <Composition
        id="Teaser-16x9"
        component={Teaser}
        durationInFrames={810}
        fps={30}
        defaultProps={{portrait: false}}
        {...fullHd}
      />
      <Composition
        id="Teaser-9x16"
        component={Teaser}
        durationInFrames={810}
        fps={30}
        width={1080}
        height={1920}
        defaultProps={{portrait: true}}
      />
      <Composition
        id="Short-16x9"
        component={Short}
        durationInFrames={1800}
        fps={30}
        {...fullHd}
      />
      <Composition
        id="FeatureFilm-16x9"
        component={FeatureFilm}
        durationInFrames={180 + 6 * 840 + 300}
        fps={30}
        {...fullHd}
      />
      <Composition
        id="UpdateDrop"
        component={UpdateDrop}
        durationInFrames={900}
        fps={30}
        {...fullHd}
        defaultProps={{
          version: 'v1.1',
          title: 'What’s new',
          items: [
            'Feature — one-line description of what changed',
            'Improvement — why a family notices',
            'Fix — what is easier now',
          ],
          cta: 'Update available',
        }}
      />
    </>
  );
};
