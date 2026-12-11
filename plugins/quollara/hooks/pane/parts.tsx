/**
 * @fileoverview Draws one titled section for each part of the incident, with
 * its status and what the part found: its headline, summary and facts, its
 * tables, what is not known yet, the agent's assessment, drafts, and the
 * calls it rests on.
 */

import type {RenderChildren} from 'claude-code';

import type {Finding, Incident, Part, Table} from '../../types';
import {
  canAnswer,
  citing,
  ENDED,
  PART_NAME,
  shownPart,
  STAGE_OF,
  statusWords,
} from '../incident';
import {fact, heading, result} from './kit';
import type {Kit} from './kit';
import {MARK, STAGE_COLOUR} from './look';

/**
 * Draws one part's section: its mark and name, its status, then what it
 * found. A part that the ticket covers from an earlier session shows the
 * ticket's headline. Each part shows its status as the agent gave it.
 *
 * @param kit - What the pane draws with.
 * @param incident - The incident.
 * @param part - The part.
 * @param calls - The log of the calls that the part's finding cites.
 * @returns The section.
 */
export function partSection(
  kit: Kit,
  incident: Incident,
  part: Part,
  calls: RenderChildren,
) {
  const {Box, Text} = kit.ui;
  const found: Finding | undefined = incident.findings[part];
  const shown = shownPart(incident, part);
  const mark = !shown?.status
    ? MARK.none
    : ENDED.includes(shown.status)
      ? MARK.ended
      : MARK.started;
  const fromTicket = found ? undefined : incident.ticket.parts[part];

  return (
    <Box flexDirection="column">
      {heading(kit, PART_NAME[part], {
        colour: STAGE_COLOUR[STAGE_OF[part]],
        mark,
        isDim: shown === undefined,
      })}
      {shown?.status && shown.status !== 'done' && (
        <Box marginTop={1}>
          {fact(kit, {
            label: 'Status',
            value: kit.clock.times(statusWords(shown)),
          })}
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
 * Draws what a part found, from its headline down to the calls it rests on.
 *
 * @param kit - What the pane draws with.
 * @param found - The part's finding.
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
