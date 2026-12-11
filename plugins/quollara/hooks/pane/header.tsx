/**
 * @fileoverview Draws the top of the pane: the incident's title and header
 * facts, the loop's progress, and the action items.
 */

import type {ActionItem, Fact, Incident} from '../../types';
import {ACTION_STATE_NAME, shownStep, STEP_NAME, STEPS} from '../incident';
import {fact, heading, labeled} from './kit';
import type {Kit} from './kit';
import {ACTION_STATE, STEP_COLOUR} from './look';

/**
 * Draws the incident's title and its header facts. The facts sit in two
 * columns when both fit side by side, each column as wide as its longest
 * label and value, and in one column otherwise.
 *
 * @param kit - What the pane draws with.
 * @param incident - The incident.
 * @param columns - The pane's width.
 * @returns The title and the facts.
 */
export function header(kit: Kit, incident: Incident, columns: number) {
  const {Box, Text} = kit.ui;
  const facts: Fact[] = [
    ...incident.header,
    {label: 'Times in', value: kit.clock.name},
  ].map(one => ({...one, value: kit.clock.value(one.value)}));
  const labelColumns = Math.max(...facts.map(one => one.label.length)) + 2;
  // The width of a column of facts: its label, its longest value, a gap.
  const span = (list: Fact[]) =>
    labelColumns +
    Math.max(...list.map(one => (one.value as string).length)) +
    3;
  const left = span(facts.filter((_, i) => i % 2 === 0));
  const right = span(facts.filter((_, i) => i % 2 === 1));
  const isTwoColumns = left + right <= columns;

  return (
    <Box flexDirection="column">
      <Text weight="semibold">{incident.title}</Text>
      <Box flexDirection="row" flexWrap="wrap" marginTop={1}>
        {facts.map((one, i) => (
          <Box width={isTwoColumns ? (i % 2 === 0 ? left : right) : columns}>
            {fact(kit, one, labelColumns)}
          </Box>
        ))}
      </Box>
    </Box>
  );
}

/**
 * Draws the loop's progress: each step by the status that the agent gave
 * it. The terminal and the desktop app draw the progress bar module; other
 * surfaces draw the steps' names in a row.
 *
 * @param kit - What the pane draws with.
 * @param incident - The incident.
 * @param columns - The pane's width.
 * @returns The progress section.
 */
export function progress(kit: Kit, incident: Incident, columns: number) {
  const {Box, Text} = kit.ui;
  const Client = 'Client' in kit.ui ? kit.ui.Client : undefined;
  // Each step's status, or "none" for a step that has not started.
  const states = STEPS.map(one => shownStep(incident, one)?.status ?? 'none');

  return (
    <Box flexDirection="column">
      {heading(kit, 'Progress')}
      <Box marginTop={1}>
        {Client ? (
          <Client
            key="progress"
            module="./progress.tsx"
            props={{states, columns}}
          />
        ) : (
          <Box flexDirection="row" gap={2} flexWrap="wrap">
            {STEPS.map((one, i) => (
              <Text
                color={states[i] !== 'none' ? STEP_COLOUR[one] : undefined}
                dimColor={states[i] === 'none'}
                weight={states[i] === 'waiting' ? 'semibold' : undefined}
              >
                {STEP_NAME[one]}
              </Text>
            ))}
          </Box>
        )}
      </Box>
    </Box>
  );
}

/**
 * Draws the action items. Each item shows its state in colour, then its note.
 *
 * @param kit - What the pane draws with.
 * @param items - The action items.
 * @returns The action items section.
 */
export function actionItems(kit: Kit, items: ActionItem[]) {
  const {Box, Text} = kit.ui;

  return (
    <Box flexDirection="column">
      {heading(kit, 'Action items')}
      <Box flexDirection="column" marginTop={1}>
        {items.length > 0 ? (
          items.map(one =>
            labeled(
              kit,
              kit.clock.times(one.label),
              <Box flexDirection="column">
                <Text color={ACTION_STATE[one.state]} weight="semibold">
                  {ACTION_STATE_NAME[one.state]}
                </Text>
                <Text>{kit.clock.times(one.note)}</Text>
              </Box>,
            ),
          )
        ) : (
          <Text dimColor>No action items.</Text>
        )}
      </Box>
    </Box>
  );
}
