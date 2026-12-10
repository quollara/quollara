/**
 * @fileoverview What the incident's ticket holds, for every tracker. The
 * ticket holds one summary, which the agent keeps current, and updates. Each
 * update covers the steps whose findings the ticket does not hold yet. This
 * module builds both as models of labeled lines, with the times already
 * written in the tracker's zone. A tracker's writer (trackers/) turns a model
 * into the tracker's own text.
 */

import type {
  ActionItem,
  Call,
  Draft,
  Fact,
  Incident,
  Step,
  Strip,
} from '../types';
import {
  ACTION_STATE_NAME,
  citing,
  headlineOf,
  STEP_NAME,
  STEPS,
} from './incident';
import {clockIn} from './time';
import type {Clock} from './time';

/** A labeled line, its value as the reader sees it. */
export interface Line {
  label: string;
  value: string;
  /** For a finding's fact, the calls that it rests on, such as "call 4". */
  source?: string;
}

/** An action item, as the reader sees it. */
export interface ActionLine {
  label: string;
  /** Where the item stands, in a word: Open or Decided. */
  state: string;
  note: string;
}

/** What one step found, as an update tells it. */
export interface FoundModel {
  step: string;
  /** The step's headline, for a step that does not lead the update. */
  headline?: string;
  /**
   * The step's summary, for a step that does not lead the update. The leading
   * step's headline and summary open the update instead.
   */
  summary?: string;
  facts: Line[];
  tables: Array<{
    title: string;
    columns: string[];
    rows: string[][];
    /** The calls that the table rests on, such as "calls 4 and 7". */
    source?: string;
  }>;
  months: Array<{title: string; lines: Line[]}>;
  meaning?: string;
}

/**
 * An update. It leads with its news, the headline and summary of its newest
 * step other than Report, then what comes next and the changed action items,
 * then each step in order.
 */
export interface UpdateModel {
  /** The step that leads the update. Missing when it carries no finding. */
  step?: string;
  headline?: string;
  /** The leading step's summary. */
  message?: string;
  /** Says which step the update corrects, when it is before the incident's. */
  correction?: string;
  next?: string;
  /** The action items that are new or changed since the ticket last showed them. */
  changed: ActionLine[];
  /** What each step found, in the loop's order. */
  found: FoundModel[];
  drafts: Draft[];
  /** The calls that the findings cite, each once, as they ran. */
  evidence: Array<{
    number: number;
    tool: string;
    time: string;
    duration: string;
    status: string;
    event: string;
    more: number;
    /** The steps whose findings cite the call. */
    citedBy: string[];
  }>;
  /** The zone the update's times are written in, by name. */
  timeZone: string;
}

/**
 * The ticket's summary. It tells the incident so far, says where it is, and
 * gives the action items.
 */
export interface SummaryModel {
  story: string;
  where: string;
  actions: ActionLine[];
}

/**
 * Writes action items as the reader sees them.
 *
 * @param items - The action items.
 * @param clock - Writes times in the tracker's zone.
 * @returns The items, each with its state in a word.
 */
function actionLines(items: ActionItem[], clock: Clock): ActionLine[] {
  return items.map(one => ({
    label: clock.times(one.label),
    state: ACTION_STATE_NAME[one.state],
    note: clock.times(one.note),
  }));
}

/**
 * Tells whether two action items say the same.
 *
 * @param one - An action item.
 * @param other - The item to compare it with.
 * @returns True when the label, the state and the note are the same.
 */
function same(one: ActionItem, other: ActionItem): boolean {
  return (
    one.label === other.label &&
    one.state === other.state &&
    one.note === other.note
  );
}

/**
 * Finds the action items that the ticket does not show yet, as they read now.
 *
 * @param incident - The incident, with its ticket as last posted.
 * @returns The action items that are new or changed.
 */
export function changedActions(incident: Incident): ActionItem[] {
  return incident.actions.filter(
    one => !incident.ticket.actions.some(other => same(one, other)),
  );
}

/**
 * Writes names as a list in a sentence, such as "A, B and C".
 *
 * @param names - The names, in order.
 * @returns The list, or an empty text when there are no names.
 */
function listed(names: string[]): string {
  return names.length < 2
    ? (names[0] ?? '')
    : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
}

/**
 * Writes where the incident is: its step, the steps done before it, the
 * earlier steps that have no finding yet, and the later steps that started
 * while the step waits.
 *
 * @param incident - The incident.
 * @returns The sentences, such as "Diagnose, step 3 of 6. Detect and Triage
 *   are done.".
 */
function where(incident: Incident): string {
  const at = STEPS.indexOf(incident.step);
  const before = STEPS.slice(0, at);
  const done = before
    .filter(one => headlineOf(incident, one) !== undefined)
    .map(one => STEP_NAME[one]);
  const missing = before
    .filter(one => headlineOf(incident, one) === undefined)
    .map(one => STEP_NAME[one]);
  const parts = [
    `${STEP_NAME[incident.step]}, step ${at + 1} of ${STEPS.length}.`,
  ];
  if (done.length > 0) {
    parts.push(`${listed(done)} ${done.length === 1 ? 'is' : 'are'} done.`);
  }
  if (missing.length > 0) {
    parts.push(
      `${listed(missing)} ${missing.length === 1 ? 'has' : 'have'} no finding yet.`,
    );
  }
  const started = STEPS.slice(at + 1)
    .filter(one => incident.findings[one] !== undefined)
    .map(one => STEP_NAME[one]);
  if (started.length > 0) {
    parts.push(
      `${listed(started)} ${started.length === 1 ? 'has' : 'have'} started.`,
    );
  }

  return parts.join(' ');
}

/**
 * Writes a fact as a line, with the calls that it rests on when it is a
 * finding's fact.
 *
 * @param one - The fact.
 * @param write - Writes the fact's value in the tracker's zone.
 * @returns The line.
 */
function line(one: Fact, write: (value: Fact['value']) => string): Line {
  return {
    label: one.label,
    value: write(one.value),
    ...(one.calls ? {source: citing(one.calls)} : {}),
  };
}

/**
 * Writes a month as lines: the number of days of each result, then the notes.
 *
 * @param strip - The month, with a tone for each day.
 * @param write - Writes a note's value in the tracker's zone.
 * @returns The month's title and lines.
 */
function month(
  strip: Strip,
  write: (one: Fact['value']) => string,
): {title: string; lines: Line[]} {
  const count = (tone: string) =>
    `${strip.days.filter(day => day === tone).length} days`;

  return {
    title: strip.title,
    lines: [
      {label: 'On time and usable', value: count('good')},
      {label: 'Late', value: count('late')},
      {label: 'Could not be used', value: count('bad')},
      ...strip.notes.map(note => line(note, write)),
    ],
  };
}

/**
 * Keeps one draft for each title: a later step knows more, so its text
 * replaces an earlier step's, in the place of the first.
 *
 * @param drafts - The drafts of the covered steps, in the order of the steps.
 * @returns One draft for each title.
 */
function oneOfEach(drafts: Draft[]): Draft[] {
  return [...new Map(drafts.map(draft => [draft.title, draft])).values()];
}

/**
 * Builds an update.
 *
 * @param incident - The incident, with its ticket as last posted.
 * @param covered - The steps whose findings the update carries, in the loop's
 *   order. The list is empty for an update of changed action items alone.
 * @param calls - The incident log.
 * @returns The update's model.
 */
export function updateModel(
  incident: Incident,
  covered: Step[],
  calls: Call[],
): UpdateModel {
  const clock = clockIn(incident.timeZone);
  const lines = (list: Fact[]) => list.map(one => line(one, clock.value));
  const latest = covered[covered.length - 1];
  // The incident's news leads. A report of the period follows the steps
  // that it counts, so it leads only an update that carries nothing else.
  const step = covered.filter(one => one !== 'report').pop() ?? latest;
  const lead = step ? incident.findings[step] : undefined;
  const headline = step ? headlineOf(incident, step) : undefined;
  const isCorrection =
    latest !== undefined &&
    STEPS.indexOf(latest) < STEPS.indexOf(incident.step);
  const next = latest ? incident.findings[latest]?.next : undefined;

  return {
    ...(step ? {step: STEP_NAME[step]} : {}),
    ...(headline ? {headline} : {}),
    ...(lead?.summary ? {message: lead.summary} : {}),
    ...(isCorrection
      ? {
          correction: `This corrects ${STEP_NAME[latest]}. The incident is at ${STEP_NAME[incident.step]}.`,
        }
      : {}),
    ...(next ? {next} : {}),
    changed: actionLines(changedActions(incident), clock),
    found: covered.flatMap(one => {
      const found = incident.findings[one];
      if (!found) {
        return [];
      }
      const isLead = one === step;

      return [
        {
          step: STEP_NAME[one],
          ...(!isLead && found.headline ? {headline: found.headline} : {}),
          ...(!isLead && found.summary ? {summary: found.summary} : {}),
          facts: lines(found.facts),
          tables: (found.tables ?? []).map(table => ({
            title: clock.times(table.title),
            columns: table.columns.map(name => clock.times(name)),
            rows: table.rows.map(row =>
              row.cells.map(value => clock.value(value)),
            ),
            ...(table.calls ? {source: citing(table.calls)} : {}),
          })),
          months: found.strip ? [month(found.strip, clock.value)] : [],
          ...(found.meaning ? {meaning: found.meaning} : {}),
        },
      ];
    }),
    drafts: oneOfEach(
      covered.flatMap(one => incident.findings[one]?.drafts ?? []),
    ),
    evidence: calls
      .filter(call => call.cited.some(one => covered.includes(one)))
      .map(call => ({
        number: call.number,
        tool: call.tool,
        time: clock.value({at: call.started}),
        duration: `${(Math.max(0, Date.parse(call.ended) - Date.parse(call.started)) / 1000).toFixed(1)} s`,
        status: call.status,
        event: call.arguments.text,
        more: call.arguments.more,
        citedBy: covered
          .filter(one => call.cited.includes(one))
          .map(one => STEP_NAME[one]),
      })),
    timeZone: clock.name,
  };
}

/**
 * Builds the ticket's summary.
 *
 * @param incident - The incident as the ticket reads after the update.
 * @param story - The whole incident so far, as a short story.
 * @returns The summary's model.
 */
export function summaryModel(incident: Incident, story: string): SummaryModel {
  return {
    story,
    where: where(incident),
    actions: actionLines(incident.actions, clockIn(incident.timeZone)),
  };
}
