/**
 * @fileoverview The small parts that the pane is drawn with: headings, labeled
 * facts and coloured result words. Each part draws with the elements of the
 * surface that shows the pane, and writes times in the incident's time zone.
 */

import type {ElementTable, RenderChildren} from 'claude-code';

import type {Fact, Tone} from '../../types';
import {citing} from '../incident';
import type {Clock} from '../time';
import {LABEL_COLUMNS, TONE} from './look';
import type {Mark} from './look';

/** What every part of the pane draws with. */
export interface Kit {
  /** The elements of the surface that shows the pane. */
  ui: ElementTable;
  /** Writes instants in the incident's time zone. */
  clock: Clock;
}

/** How a heading looks. */
export interface HeadingLook {
  /** The title's colour. The text's own colour when it is not given. */
  colour?: string;
  /** The mark before the title. */
  mark?: Mark;
  /** Draws the title dimmed, as for a step that is not reached yet. */
  isDim?: boolean;
}

/**
 * Draws a section's title in capitals, after its mark when it has one.
 *
 * @param kit - What the pane draws with.
 * @param title - The section's title.
 * @param look - How the heading looks.
 * @returns The heading.
 */
export function heading(kit: Kit, title: string, look: HeadingLook = {}) {
  const {Box, Text} = kit.ui;
  const {colour, mark, isDim = false} = look;

  return (
    <Box flexDirection="row" gap={1} marginTop={1}>
      {mark && (
        <Text weight="semibold" color={mark.colour} dimColor={!mark.colour}>
          {mark.text}
        </Text>
      )}
      <Text
        weight="semibold"
        color={isDim ? undefined : colour}
        dimColor={isDim}
      >
        {title.toUpperCase()}
      </Text>
    </Box>
  );
}

/**
 * Draws a label in its column, with its value beside it.
 *
 * @param kit - What the pane draws with.
 * @param label - The label.
 * @param value - What to draw beside the label.
 * @param labelColumns - The width of the label's column.
 * @returns The labeled value.
 */
export function labeled(
  kit: Kit,
  label: string,
  value: RenderChildren,
  labelColumns = LABEL_COLUMNS,
) {
  const {Box, Text} = kit.ui;

  return (
    <Box flexDirection="row">
      <Box width={labelColumns} flexShrink={0}>
        <Text dimColor>{label}</Text>
      </Box>
      <Box flexDirection="column" flexGrow={1} flexShrink={1}>
        {value}
      </Box>
    </Box>
  );
}

/**
 * Draws one labeled fact, with any time in the incident's time zone. A
 * finding's fact shows the calls that it rests on beside it, or "no call".
 *
 * @param kit - What the pane draws with.
 * @param one - The fact.
 * @param labelColumns - The width of the label's column.
 * @returns The fact.
 */
export function fact(kit: Kit, one: Fact, labelColumns = LABEL_COLUMNS) {
  const {Box, Text} = kit.ui;
  const value = <Text>{kit.clock.value(one.value)}</Text>;

  return labeled(
    kit,
    one.label,
    one.calls ? (
      <Box flexDirection="row" gap={2}>
        <Box flexGrow={1} flexShrink={1}>
          {value}
        </Box>
        <Box flexShrink={0}>
          <Text dimColor>{citing(one.calls)}</Text>
        </Box>
      </Box>
    ) : (
      value
    ),
    labelColumns,
  );
}

/**
 * Draws a result word in its result's colour.
 *
 * @param kit - What the pane draws with.
 * @param word - The word.
 * @param tone - How the delivery went.
 * @returns The coloured word.
 */
export function result(kit: Kit, word: string, tone: Tone) {
  const {Text} = kit.ui;

  return <Text color={TONE[tone].colour}>{word}</Text>;
}
