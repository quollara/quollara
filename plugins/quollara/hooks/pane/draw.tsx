/**
 * @fileoverview Draws the incident pane.
 *
 * The pane shows one incident, read from top to bottom like a report: a
 * header of labeled facts, the loop's progress, the action items, then one
 * titled section for each step of the data incident loop, with what the step
 * found. The pane shows each MCP call, raw, under the findings that cite it,
 * and shows the calls that no finding cites apart, so that none is hidden.
 */

import type {ElementTable} from 'claude-code';

import type {Call, Incident} from '../../types';
import {STEPS} from '../incident';
import {clockIn} from '../time';
import {callLog} from './calls';
import type {LogView} from './calls';
import {actionItems, header, progress} from './header';
import {heading} from './kit';
import type {Kit} from './kit';
import {stepSection} from './steps';

/** What the pane shows. */
export interface PaneView extends LogView {
  /** The open incident, or null before the agent opens one. */
  incident: Incident | null;
  /** Every call that the incident log keeps, by number. */
  calls: Call[];
}

/**
 * Draws the incident pane.
 *
 * @param ui - The elements of the surface that shows the pane.
 * @param bodyColumns - The width of the pane's body.
 * @param view - What the pane shows.
 * @returns The pane.
 */
export function drawPane(
  ui: ElementTable,
  bodyColumns: number,
  view: PaneView,
) {
  const {incident, calls: log} = view;
  const kit: Kit = {ui, clock: clockIn(incident?.timeZone ?? 'UTC')};
  const columns = Math.max(40, bodyColumns - 2);

  return incident
    ? report(kit, view, incident, log, columns)
    : waiting(kit, view, log, columns);
}

/**
 * Draws the pane before the agent opens an incident, with the calls it has
 * made so far.
 *
 * @param kit - What the pane draws with.
 * @param view - Which logs are open.
 * @param log - Every call that the agent made so far.
 * @param columns - The pane's width.
 * @returns The pane.
 */
function waiting(kit: Kit, view: LogView, log: Call[], columns: number) {
  const {Box, Text} = kit.ui;
  const uncited = log.filter(call => call.cited.length === 0);

  return (
    <Box flexDirection="column" paddingX={1} width={columns}>
      <Text weight="semibold">No incident open yet</Text>
      <Box marginTop={1}>
        <Text dimColor>The agent opens the incident with open_incident.</Text>
      </Box>
      {callLog(kit, view, 'log-other', uncited, 'Calls the agent made so far')}
    </Box>
  );
}

/**
 * Draws the open incident as a report, from its header to the calls that no
 * finding cites.
 *
 * @param kit - What the pane draws with.
 * @param view - Which logs are open.
 * @param incident - The incident.
 * @param log - Every call that the agent made.
 * @param columns - The pane's width.
 * @returns The pane.
 */
function report(
  kit: Kit,
  view: LogView,
  incident: Incident,
  log: Call[],
  columns: number,
) {
  const {Box} = kit.ui;
  const uncited = log.filter(call => call.cited.length === 0);

  return (
    <Box flexDirection="column" paddingX={1} width={columns}>
      {header(kit, incident, columns)}
      {progress(kit, incident.step, columns)}
      {actionItems(kit, incident.actions)}
      {STEPS.map(step =>
        stepSection(
          kit,
          incident,
          step,
          callLog(
            kit,
            view,
            `log-${step}`,
            log.filter(call => call.cited.includes(step)),
          ),
        ),
      )}
      {uncited.length > 0 && heading(kit, 'Other calls')}
      {callLog(
        kit,
        view,
        'log-other',
        uncited,
        'Calls no finding names, kept so none is hidden.',
      )}
    </Box>
  );
}
