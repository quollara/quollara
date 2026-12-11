/**
 * @fileoverview What the incident's ticket holds, for every tracker. The
 * ticket holds one summary, which the agent keeps current, and updates. Each
 * update covers the parts whose findings the ticket does not hold yet. This
 * module builds both as models of labeled lines, with the times already
 * written in the tracker's zone. A tracker's writer (trackers/) turns a model
 * into the tracker's own text.
 */

import type {ActionItem, Call, Draft, Fact, Incident, Part} from '../types';
import {
  ACTION_STATE_NAME,
  canAnswer,
  citing,
  headlineOf,
  PART_NAME,
  shownPart,
  STAGE_NAME,
  stageWords,
  STAGES,
  statusWords,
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

/** A question that no call answered, as the reader sees it. */
export interface UnknownLine {
  question: string;
  /** Who can answer, as a sentence, such as "The producer can answer.". */
  whoCanAnswer: string;
}

/** What one part found, as an update tells it. */
export interface FoundModel {
  part: string;
  /** True when the ticket already held a finding for this part. */
  isUpdated: boolean;
  /** The part's headline, for a part that does not lead the update. */
  headline?: string;
  /**
   * The part's summary, for a part that does not lead the update. The leading
   * part's headline and summary open the update instead.
   */
  summary?: string;
  /** The part's status in words, such as "waits on the producer's answer". */
  status: string;
  facts: Line[];
  tables: Array<{
    title: string;
    columns: string[];
    rows: string[][];
    /** The calls that the table rests on, such as "calls 4 and 7". */
    source?: string;
  }>;
  unknowns: UnknownLine[];
  /** The agent's own reading or proposal. */
  assessment: Line[];
}

/**
 * An update. It leads with its news, the headline and summary of its newest
 * part, then the changed action items, then each part in order.
 */
export interface UpdateModel {
  /** The part that leads the update. Missing when it carries no finding. */
  part?: string;
  /** True when the ticket already held a finding for the leading part. */
  isUpdated?: boolean;
  headline?: string;
  /** The leading part's summary. */
  message?: string;
  /** The leading part's status in words. */
  status?: string;
  /** The action items that are new or changed since the ticket last showed them. */
  changed: ActionLine[];
  /** What each part found, in order. */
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
    /** The parts whose findings cite the call. */
    citedBy: string[];
  }>;
  /** The zone the update's times are written in, by name. */
  timeZone: string;
}

/**
 * The ticket's summary. It tells the incident so far, says where each stage
 * stands, and gives the action items.
 */
export interface SummaryModel {
  story: string;
  /** Each stage, in order, with its status in words. */
  stages: Array<{stage: string; status: string}>;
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
 * Keeps one draft for each title: a later part knows more, so its text
 * replaces an earlier part's, in the place of the first.
 *
 * @param drafts - The drafts of the covered parts, in the order of the parts.
 * @returns One draft for each title.
 */
function oneOfEach(drafts: Draft[]): Draft[] {
  return [...new Map(drafts.map(draft => [draft.title, draft])).values()];
}

/**
 * Builds an update.
 *
 * @param incident - The incident, with its ticket as last posted.
 * @param covered - The parts whose findings the update carries, in order. The
 *   list is empty for an update of changed action items alone.
 * @param calls - The incident log.
 * @returns The update's model.
 */
export function updateModel(
  incident: Incident,
  covered: Part[],
  calls: Call[],
): UpdateModel {
  const clock = clockIn(incident.timeZone);
  const lines = (list: Fact[]) => list.map(one => line(one, clock.value));
  // The incident's news leads: the newest part of the data's own story. A
  // proposal to prevent the next failure leads only an update that carries
  // nothing else.
  const part =
    covered.filter(one => one !== 'prevent').pop() ??
    covered[covered.length - 1];
  const lead = part ? incident.findings[part] : undefined;
  const headline = part ? headlineOf(incident, part) : undefined;
  // The mod saw the ticket hold this part's finding before.
  const isHeld = (one: Part) => incident.ticket.parts[one] !== undefined;
  const status = (one: Part) =>
    clock.times(statusWords(shownPart(incident, one)));

  return {
    ...(part
      ? {part: PART_NAME[part], isUpdated: isHeld(part), status: status(part)}
      : {}),
    ...(headline ? {headline} : {}),
    ...(lead?.summary ? {message: lead.summary} : {}),
    changed: actionLines(changedActions(incident), clock),
    found: covered.flatMap(one => {
      const found = incident.findings[one];
      if (!found) {
        return [];
      }
      const isLead = one === part;

      return [
        {
          part: PART_NAME[one],
          isUpdated: isHeld(one),
          ...(!isLead && found.headline ? {headline: found.headline} : {}),
          ...(!isLead && found.summary ? {summary: found.summary} : {}),
          status: status(one),
          facts: lines(found.facts),
          tables: (found.tables ?? []).map(table => ({
            title: clock.times(table.title),
            columns: table.columns.map(name => clock.times(name)),
            rows: table.rows.map(row =>
              row.cells.map(value => clock.value(value)),
            ),
            ...(table.calls ? {source: citing(table.calls)} : {}),
          })),
          unknowns: (found.unknowns ?? []).map(one => ({
            question: clock.times(one.question),
            whoCanAnswer: canAnswer(clock.times(one.whoCanAnswer)),
          })),
          assessment: lines(found.assessment ?? []),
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
          .map(one => PART_NAME[one]),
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
  const clock = clockIn(incident.timeZone);

  return {
    story,
    stages: STAGES.map(one => ({
      stage: STAGE_NAME[one],
      status: clock.times(stageWords(incident, one)),
    })),
    actions: actionLines(incident.actions, clock),
  };
}
