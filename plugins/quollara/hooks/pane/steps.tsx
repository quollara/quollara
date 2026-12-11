/**
 * @fileoverview Draws one titled section for each step of the data incident
 * loop, with its status and what the step found: its headline, summary and
 * facts, its tables or calendar, what is not known yet, the agent's
 * assessment, drafts, and the calls it rests on.
 */

import type {RenderChildren} from 'claude-code';

import type {Finding, Incident, Step, Strip, Table, Tone} from '../../types';
import {canAnswer, citing, shownStep, STEP_NAME} from '../incident';
import {fact, heading, result} from './kit';
import type {Kit} from './kit';
import {MARK, STEP_COLOUR, TONE} from './look';

/**
 * Draws one step's section: its mark and name, what it waits on, then what
 * it found. A step that the ticket covers from an earlier session shows the
 * ticket's headline. Each step shows its status as the agent gave it.
 *
 * @param kit - What the pane draws with.
 * @param incident - The incident.
 * @param step - The step.
 * @param calls - The log of the calls that the step's finding cites.
 * @returns The section.
 */
export function stepSection(
  kit: Kit,
  incident: Incident,
  step: Step,
  calls: RenderChildren,
) {
  const {Box, Text} = kit.ui;
  const found: Finding | undefined = incident.findings[step];
  const shown = shownStep(incident, step);
  const mark =
    shown?.status === 'done'
      ? MARK.done
      : shown?.status === 'waiting'
        ? MARK.waiting
        : MARK.notStarted;
  const fromTicket = found ? undefined : incident.ticket.steps[step];

  return (
    <Box flexDirection="column">
      {heading(kit, STEP_NAME[step], {
        colour: STEP_COLOUR[step],
        mark,
        isDim: shown === undefined,
      })}
      {shown?.status === 'waiting' && (
        <Box marginTop={1}>
          {fact(kit, {label: 'Waits on', value: shown.waitingOn ?? ''})}
        </Box>
      )}
      {fromTicket !== undefined && (
        <Box flexDirection="column" marginTop={1}>
          <Text weight="semibold">{fromTicket.headline}</Text>
          <Text dimColor>On the ticket, from an earlier session.</Text>
        </Box>
      )}
      {found && finding(kit, found, calls)}
    </Box>
  );
}

/**
 * Draws what a step found, from its headline down to the calls it rests on.
 *
 * @param kit - What the pane draws with.
 * @param found - The step's finding.
 * @param calls - The log of the calls that the finding cites.
 * @returns The finding.
 */
function finding(kit: Kit, found: Finding, calls: RenderChildren) {
  const {Box, Text} = kit.ui;
  const isIntroduced = [found.headline, found.summary].some(Boolean);

  return (
    <Box flexDirection="column" marginTop={1}>
      {found.headline && <Text weight="semibold">{found.headline}</Text>}
      {found.summary && (
        <Box marginTop={found.headline ? 1 : 0}>
          {fact(kit, {label: 'In short', value: found.summary})}
        </Box>
      )}
      {isIntroduced && found.facts.length > 0 && <Box marginTop={1} />}
      {found.facts.map(one => fact(kit, one))}
      {found.tables?.map(one => table(kit, one))}
      {found.strip && calendar(kit, found.strip)}
      {found.unknowns && found.unknowns.length > 0 && (
        <Box flexDirection="column" marginTop={1}>
          {found.unknowns.map(one =>
            fact(kit, {
              label: 'Not known yet',
              value: `${one.question} ${canAnswer(one.whoCanAnswer)}`,
            }),
          )}
        </Box>
      )}
      {found.assessment && found.assessment.length > 0 && (
        <Box flexDirection="column" marginTop={1}>
          <Text dimColor>Assessment</Text>
          {found.assessment.map(one => fact(kit, one))}
        </Box>
      )}
      {found.drafts?.map(draft => (
        <Box marginTop={1}>
          {fact(kit, {label: `Draft: ${draft.title}`, value: draft.text})}
        </Box>
      ))}
      {calls}
    </Box>
  );
}

/**
 * Draws a table with its title, the calls that it rests on, and its column
 * headings. A row's tone colours its last cell.
 *
 * @param kit - What the pane draws with.
 * @param raw - The table, with times as the agent gave them.
 * @returns The table.
 */
function table(kit: Kit, raw: Table) {
  const {Box, Text} = kit.ui;
  const heads = raw.columns.map(kit.clock.times);
  const rows = raw.rows.map(row => ({
    ...row,
    cells: row.cells.map(kit.clock.value),
  }));
  // Each column is as wide as its widest cell, and a gap.
  const widths = heads.map(
    (name, i) =>
      Math.max(name.length, ...rows.map(row => (row.cells[i] ?? '').length)) +
      3,
  );
  const last = heads.length - 1;

  return (
    <Box flexDirection="column" marginTop={1}>
      <Box flexDirection="row" gap={2}>
        <Text weight="semibold">{raw.title}</Text>
        {raw.calls && <Text dimColor>{citing(raw.calls)}</Text>}
      </Box>
      <Box flexDirection="row">
        {heads.map((name, i) => (
          <Box width={widths[i]} flexShrink={0}>
            <Text dimColor>{name}</Text>
          </Box>
        ))}
      </Box>
      {rows.map(row => (
        <Box flexDirection="row">
          {row.cells.map((cell, i) => (
            <Box width={widths[i]} flexShrink={0}>
              {i === last && row.tone ? (
                result(kit, cell, row.tone)
              ) : (
                <Text>{cell}</Text>
              )}
            </Box>
          ))}
        </Box>
      ))}
    </Box>
  );
}

/**
 * Draws a month as a calendar, with each day's number in the colour of how
 * its delivery went, then a legend and the month's notes.
 *
 * @param kit - What the pane draws with.
 * @param month - The month.
 * @returns The calendar.
 */
function calendar(kit: Kit, month: Strip) {
  const {Box, Text} = kit.ui;
  // Monday first: getUTCDay gives Sunday as 0.
  const first =
    (new Date(Date.UTC(month.year, month.month - 1, 1)).getUTCDay() + 6) % 7;
  const cells: Array<number | null> = [
    ...Array.from({length: first}, () => null),
    ...month.days.map((_, i) => i + 1),
  ];
  const weeks = Array.from({length: Math.ceil(cells.length / 7)}, (_, w) =>
    cells.slice(w * 7, w * 7 + 7),
  );

  return (
    <Box flexDirection="column" marginTop={1}>
      <Text weight="semibold">{month.title}</Text>
      <Box flexDirection="row">
        {['Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa', 'Su'].map(day => (
          <Box width={4}>
            <Text dimColor>{day}</Text>
          </Box>
        ))}
      </Box>
      {weeks.map(week => (
        <Box flexDirection="row">
          {week.map(day => (
            <Box width={4}>
              {day === null ? (
                <Text> </Text>
              ) : (
                result(
                  kit,
                  String(day).padStart(2, ' '),
                  month.days[day - 1] ?? 'good',
                )
              )}
            </Box>
          ))}
        </Box>
      ))}
      <Box flexDirection="row" gap={2} marginTop={1} flexWrap="wrap">
        {(['good', 'late', 'bad'] as Tone[]).map(tone => (
          <Box>{result(kit, TONE[tone].name, tone)}</Box>
        ))}
      </Box>
      <Box flexDirection="column" marginTop={1}>
        {month.notes.map(note => fact(kit, note))}
      </Box>
    </Box>
  );
}
