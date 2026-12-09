/**
 * @fileoverview The progress bar of the data incident loop. The surface draws it
 * on its own frame clock, so its pulse costs the hooks module nothing. Each step
 * has the colour that the docs' loop diagram gives it, in the middle shade,
 * which reads on light and dark backgrounds. Done steps are full, the current
 * step pulses, and later steps are grey. The bar is still for a person who asks
 * for less motion.
 */

import type {ClientModule} from 'claude-code';

// A Client's props are plain JSON, which an interface cannot promise.
// eslint-disable-next-line @typescript-eslint/consistent-type-definitions
type Props = {
  current: string;
  columns: number;
};

const STEPS = [
  {id: 'detect', name: 'Detect', colour: '#f43f5e'},
  {id: 'triage', name: 'Triage', colour: '#f97316'},
  {id: 'diagnose', name: 'Diagnose', colour: '#8b5cf6'},
  {id: 'resolve', name: 'Resolve', colour: '#3b82f6'},
  {id: 'prevent', name: 'Prevent', colour: '#22c55e'},
  {id: 'report', name: 'Report', colour: '#06b6d4'},
];
const GREY = '#8a8a8a';
// How far the current step's colour moves toward grey, frame by frame: one
// slow breath every 1.6 seconds.
const BREATH = [0, 0.2, 0.45, 0.6, 0.45, 0.2];
const FRAME_MS = 270;

/**
 * Mixes two hex colours.
 *
 * @param from - The colour at share 0, such as #f43f5e.
 * @param to - The colour at share 1.
 * @param share - How far to move from `from` toward `to`, from 0 to 1.
 * @returns The mixed colour, as hex.
 */
function mix(from: string, to: string, share: number): string {
  const channel = (hex: string, i: number) =>
    parseInt(hex.slice(1 + 2 * i, 3 + 2 * i), 16);
  const parts = [0, 1, 2].map(i =>
    Math.round(channel(from, i) + (channel(to, i) - channel(from, i)) * share)
      .toString(16)
      .padStart(2, '0'),
  );

  return `#${parts.join('')}`;
}

/** Draws the progress bar. Its props are the current step and the width. */
export const Progress: ClientModule<Props, number> = (props, surface) => {
  const {Box, Text} = surface.elements;
  if (surface.state === undefined) {
    surface.setState(0);
    surface.every(FRAME_MS, () => {
      if (surface.isWindowFocused && !surface.isMotionReduced) {
        surface.setState(((surface.state ?? 0) + 1) % BREATH.length);
      }
    });
  }
  const frame = surface.isMotionReduced ? 0 : (surface.state ?? 0);
  const at = STEPS.findIndex(step => step.id === props.current);
  const width = Math.max(8, Math.floor(props.columns / STEPS.length));

  return (
    <Box flexDirection="row">
      {STEPS.map((step, i) => {
        const isDone = i < at;
        const isCurrent = i === at;
        const colour = isCurrent
          ? mix(step.colour, GREY, BREATH[frame] ?? 0)
          : isDone
            ? step.colour
            : GREY;
        const bar = (isDone || isCurrent ? '━' : '─').repeat(width - 1);

        return (
          <Box flexDirection="column" width={width}>
            <Text color={colour}>{bar}</Text>
            <Text
              color={isDone || isCurrent ? step.colour : undefined}
              dimColor={!isDone && !isCurrent}
              weight={isCurrent ? 'semibold' : undefined}
            >
              {step.name}
            </Text>
          </Box>
        );
      })}
    </Box>
  );
};
