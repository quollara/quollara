/**
 * @fileoverview Writes the ticket's text for GitHub issues, in
 * GitHub-flavoured Markdown. Each text leads with its news, then tells the
 * rest in titled sections. Facts are lists with bold labels, tables hold only
 * rows of data, and the raw calls fold under <details>. The summary sits at
 * the top of the issue's body and ends with a hidden line, so the agent can
 * replace it and keep the rest of the body. How to act on the issue is in
 * the GitHub guide of the skill quollara-records-and-trackers.
 */

import type {ActionLine, Line, SummaryModel, UpdateModel} from '../ticket';
import type {TrackerWriter} from '.';

/** The summary's title. */
const SUMMARY_TITLE = '## Incident summary';

/** The summary's last line, hidden on GitHub. The body's text after it is not the summary. */
const SUMMARY_END = '<!-- end of the incident summary -->';

/**
 * Writes labeled facts as a list, each label in bold.
 *
 * @param list - The facts.
 * @returns The list's Markdown.
 */
function facts(list: Line[]): string {
  return list
    .map(
      one =>
        `- **${one.label}:** ${oneLine(one.value)}${one.source ? ` (${one.source})` : ''}`,
    )
    .join('\n');
}

/**
 * Writes action items as a list. Each item's state and note sit in a quote
 * under it, which GitHub draws as a muted side note.
 *
 * @param list - The action items.
 * @returns The list's Markdown.
 */
function actionItems(list: ActionLine[]): string {
  return list
    .map(
      one =>
        `- **${oneLine(one.label)}**\n\n    > **${one.state}.** ${oneLine(one.note)}`,
    )
    .join('\n\n');
}

/**
 * Writes text on one line, so that it stays in its list item or table cell.
 *
 * @param text - The text.
 * @returns The text, with each line break as a space.
 */
function oneLine(text: string): string {
  return text.replace(/\s*\r?\n\s*/g, ' ');
}

/**
 * Writes a table cell, with each bar escaped so that it does not end the
 * cell.
 *
 * @param text - The cell's text.
 * @returns The cell's Markdown.
 */
function cell(text: string): string {
  return oneLine(text).replace(/\|/g, '\\|');
}

/**
 * Writes a table with its title above it.
 *
 * @param title - The table's title.
 * @param columns - The column names.
 * @param rows - The rows, one text for each column.
 * @returns The table's Markdown.
 */
function table(title: string, columns: string[], rows: string[][]): string {
  return [
    `**${title}**`,
    '',
    `| ${columns.map(cell).join(' | ')} |`,
    `| ${columns.map(() => '---').join(' | ')} |`,
    ...rows.map(row => `| ${row.map(cell).join(' | ')} |`),
  ].join('\n');
}

/**
 * Writes text as a quote, line by line.
 *
 * @param text - The text.
 * @returns The quote's Markdown.
 */
function quote(text: string): string {
  return text
    .split(/\r?\n/)
    .map(line => (line ? `> ${line}` : '>'))
    .join('\n');
}

/**
 * Writes the cited calls, folded: a table of the calls, then each call's raw
 * arguments.
 *
 * @param calls - The calls that the update's findings cite.
 * @returns The folded block, or nothing when no call is cited.
 */
function evidence(calls: UpdateModel['evidence']): string[] {
  if (calls.length === 0) {
    return [];
  }
  const rows = calls.map(call => [
    String(call.number),
    `\`${call.tool}\``,
    call.time,
    call.duration,
    call.status,
    call.citedBy.join(', '),
  ]);
  const raw = calls.map(call =>
    [
      `**Call ${call.number}**`,
      '',
      '```json',
      call.event,
      '```',
      ...(call.more > 0
        ? [
            `_… ${call.more.toLocaleString('en-US')} more characters in the session's log_`,
          ]
        : []),
    ].join('\n'),
  );
  const count = `${calls.length} call${calls.length === 1 ? '' : 's'}`;

  return [
    [
      `<details><summary>Evidence: ${count}, as they ran</summary>`,
      '',
      table(
        'The calls',
        ['Call', 'Tool', 'Time', 'Duration', 'Status', 'Cited by'],
        rows,
      ),
      '',
      raw.join('\n\n'),
      '',
      '</details>',
    ].join('\n'),
  ];
}

/**
 * Writes the questions that no call answered, each with who can answer it.
 *
 * @param list - The questions.
 * @returns The list's Markdown.
 */
function unknowns(list: UpdateModel['found'][number]['unknowns']): string {
  return list
    .map(one => `- ${oneLine(one.question)} ${oneLine(one.whoCanAnswer)}`)
    .join('\n');
}

/**
 * Writes a part's heading: its name, "updated" when the ticket held the
 * part's finding before, and its headline.
 *
 * @param part - The part's name.
 * @param isUpdated - Whether the ticket held the part's finding before.
 * @param headline - The part's headline, if any.
 * @returns The heading's text, without its Markdown level.
 */
function partTitle(
  part: string,
  isUpdated: boolean | undefined,
  headline: string | undefined,
): string {
  const name = isUpdated ? `${part}, updated` : part;

  return headline ? `${name}: ${headline}` : name;
}

/**
 * Writes what one part found: its heading, its summary and status, its facts
 * and tables, what is not known yet, and the agent's assessment.
 *
 * @param found - What the part found.
 * @returns The section's Markdown, or nothing when the part adds nothing to
 *   the update's lead.
 */
function section(found: UpdateModel['found'][number]): string[] {
  const body = [
    ...(found.summary ? [found.summary] : []),
    ...(found.headline ? [statusLine(found.status)] : []),
    ...(found.facts.length > 0 ? [facts(found.facts)] : []),
    ...found.tables.map(one =>
      [
        table(one.title, one.columns, one.rows),
        ...(one.source ? [`<sub>From ${one.source}.</sub>`] : []),
      ].join('\n\n'),
    ),
    ...(found.unknowns.length > 0
      ? [`**Not known yet**\n\n${unknowns(found.unknowns)}`]
      : []),
    ...(found.assessment.length > 0
      ? [`**Assessment**\n\n${facts(found.assessment)}`]
      : []),
  ];
  if (body.length === 0) {
    return [];
  }

  return [
    `### ${partTitle(found.part, found.isUpdated, found.headline)}`,
    ...body,
  ];
}

/**
 * Writes a part's status as a line of its own.
 *
 * @param status - The status in words.
 * @returns The line's Markdown.
 */
function statusLine(status: string): string {
  return `**Status:** ${oneLine(status)}.`;
}

/**
 * Writes an update. Its news comes first: the leading part's headline,
 * summary and status, and the changed action items. Each part follows in
 * order, then the drafts and the folded evidence.
 *
 * @param model - The update's model.
 * @returns The update's Markdown.
 */
function update(model: UpdateModel): string {
  const title = model.part
    ? `## ${partTitle(model.part, model.isUpdated, model.headline)}`
    : '## Action items, new or changed';
  const parts = [title];
  if (model.message) {
    parts.push(model.message);
  }
  if (model.status) {
    parts.push(statusLine(model.status));
  }
  if (model.changed.length > 0) {
    if (model.part) {
      parts.push('### Action items, new or changed');
    }
    parts.push(actionItems(model.changed));
  }
  parts.push(...model.found.flatMap(section));
  for (const draft of model.drafts) {
    parts.push(`### Draft: ${draft.title}`, quote(draft.text));
  }
  parts.push(...evidence(model.evidence));
  parts.push(`<sub>Times are in ${model.timeZone}.</sub>`);

  return parts.join('\n\n');
}

/**
 * Writes the summary, which the agent keeps current at the top of the
 * issue's body.
 *
 * @param model - The summary's model.
 * @returns The summary's Markdown, ending with its hidden last line.
 */
function summary(model: SummaryModel): string {
  return [
    SUMMARY_TITLE,
    model.story,
    `**Where it is:**\n\n${model.stages
      .map(one => `- **${one.stage}:** ${oneLine(one.status)}.`)
      .join('\n')}`,
    '### Action items',
    model.actions.length > 0 ? actionItems(model.actions) : 'No action items.',
    '<sub>The agent keeps this summary current. The comments below tell each part in full.</sub>',
    SUMMARY_END,
  ].join('\n\n');
}

/** The writer of GitHub issues. */
export const github: TrackerWriter = {name: 'GitHub', summary, update};
