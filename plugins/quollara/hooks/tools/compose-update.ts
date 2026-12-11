/**
 * @fileoverview The tool compose_update. It writes the ticket's text from what
 * the pane holds, in the incident's tracker's format. It posts nothing: the
 * agent posts with the tracker's own MCP server, where the person sees each
 * write and can be asked first. The mod counts an update as on the ticket only
 * when it sees a call that posts it. So the next update holds what the ticket
 * does not show yet.
 */

import type {Call, Incident, Part, Pending, TicketPart} from '../../types';
import {headlineOf, NOT_OPEN, PARTS} from '../incident';
import {changedActions, summaryModel, updateModel} from '../ticket';
import {TRACKERS} from '../trackers';

/** The tool's name, description and input schema, as the agent reads them. */
export const COMPOSE_UPDATE = {
  name: 'compose_update',
  title: 'Compose update',
  description: [
    "Writes the ticket's text from the incident pane, in the format of the incident's tracker.",
    'The summary tells the whole incident, and the ticket keeps it current. Editing it notifies nobody.',
    'With update true, it also writes an update. An update is a comment that holds every finding that is not on the ticket yet, and the action items that changed.',
    "A comment takes the team's attention, so ask for one only when the team needs to know. That is when an action item is new or changed, when a stage's status changes, or when the session ends with findings that the ticket does not hold.",
    'Otherwise, ask for the summary alone.',
    "It posts nothing. Post the texts with the tracker's MCP server. With update true, it refuses when nothing is new.",
    'The incident counts the update as posted when an MCP call that posts it succeeds.',
  ].join(' '),
  inputSchema: {
    type: 'object',
    properties: {
      story: {
        type: 'string',
        description:
          "The whole incident so far, for the ticket's summary, as a short story of two to four sentences. Tell what happened, what it meant for the data's consumers, the cause, and what is being done to resolve and prevent it.",
      },
      update: {
        type: 'boolean',
        description:
          'true to write an update comment with the summary, when the team needs to know. false for the summary alone.',
      },
    },
    required: ['story', 'update'],
    additionalProperties: false,
  },
} as const;

/** The tool's input, as its schema allows it. */
export interface ComposeUpdateInput {
  story: string;
  update: boolean;
}

/**
 * Writes the ticket's summary, and with input.update one update. The update
 * covers every finding that the ticket does not hold yet, and the changed
 * action items.
 *
 * The summary alone changes nothing in the incident: the next update still
 * covers every finding that the ticket does not hold. With an update, the
 * returned incident holds it as pending, with a marker. The update counts as
 * posted only when notePosted sees a call that posts the marker.
 *
 * @param incident - The incident open in this session, or null.
 * @param calls - The incident log.
 * @param input - The tool's input.
 * @returns The text for the agent and the incident with the pending update,
 *   or an error for the agent when no incident is open or nothing is new.
 */
export function composeUpdate(
  incident: Incident | null,
  calls: Call[],
  input: ComposeUpdateInput,
): {incident: Incident; text: string} | {error: string} {
  if (!incident) {
    return {error: NOT_OPEN};
  }
  const writer = TRACKERS[incident.tracker];
  if (!input.update) {
    const summaryText = writer.summary(summaryModel(incident, input.story));

    return {incident, text: posting(incident, summaryText)};
  }
  // Every part whose finding is not on the ticket as it reads now.
  const covered = PARTS.filter(one => {
    const finding = incident.findings[one];

    return (
      finding !== undefined && JSON.stringify(finding) !== incident.posted[one]
    );
  });
  if (covered.length === 0 && changedActions(incident).length === 0) {
    return {
      error:
        'Nothing is new to post. The ticket holds every finding and action item as they read now.',
    };
  }
  const updateText = writer.update(updateModel(incident, covered, calls));
  const pending: Pending = {
    parts: covered.map(one => ({
      part: one,
      shown: shownOnTicket(incident, one),
      finding: JSON.stringify(incident.findings[one]),
    })),
    actions: incident.actions,
    marker: updateText.split('\n')[0] ?? updateText,
  };
  // The summary reads as the ticket will once this update is posted.
  const after: Incident = {
    ...incident,
    ticket: {
      parts: {
        ...incident.ticket.parts,
        ...Object.fromEntries(pending.parts.map(one => [one.part, one.shown])),
      },
      actions: incident.actions,
    },
  };
  const summaryText = writer.summary(summaryModel(after, input.story));

  return {
    incident: {...incident, pending},
    text: posting(after, summaryText, updateText),
  };
}

/**
 * Gives a part as the ticket shows it once its finding is posted.
 *
 * @param incident - The incident.
 * @param part - A part that has a finding.
 * @returns The part's headline, status and the team's answer.
 */
function shownOnTicket(incident: Incident, part: Part): TicketPart {
  const found = incident.findings[part];

  return {
    headline: headlineOf(incident, part) ?? '',
    status: found?.status ?? 'done',
    ...(found?.waitingOn ? {waitingOn: found.waitingOn} : {}),
    ...(found?.answer ? {answer: found.answer.quote} : {}),
  };
}

/** The line that starts the texts in compose_update's result. */
export const TEXTS_START = '----- summary -----';

/**
 * Writes the tool's result: how to post the texts, then the texts. The
 * instructions are the same for every tracker.
 *
 * @param incident - The incident as the ticket reads once the texts are posted.
 * @param summary - The summary, in the tracker's format.
 * @param update - The update, in the tracker's format, when there is one.
 * @returns The tool's result.
 */
function posting(incident: Incident, summary: string, update?: string): string {
  return [
    update === undefined
      ? "Post the summary below on the incident's ticket with the tracker's MCP server, as it is."
      : "Post the two texts below on the incident's ticket with the tracker's MCP server, each as it is.",
    "1. Put the summary in place of the ticket's summary, where the tracker's guide in",
    '   quollara-records-and-trackers says the summary is. If the ticket has no summary, add this one there.',
    ...(update === undefined
      ? []
      : [
          "2. Add the update to the ticket, after the ticket's earlier updates.",
        ]),
    'Then show the stages that have not ended, and whether an action item is open,',
    "as the tracker's guide says. Change the ticket's state or close it only as the ticket convention of",
    'quollara-incident says.',
    '',
    TEXTS_START,
    summary,
    ...(update === undefined ? [] : ['----- update -----', update]),
    '----- end -----',
  ].join('\n');
}

/**
 * Tells whether any text in a value holds the marker.
 *
 * @param value - A call's input, at any depth.
 * @param marker - The pending update's marker.
 * @returns True when a text in the value holds the marker.
 */
function holds(value: unknown, marker: string): boolean {
  if (typeof value === 'string') {
    return value.includes(marker);
  }
  if (Array.isArray(value)) {
    return value.some(one => holds(one, marker));
  }
  if (value && typeof value === 'object') {
    return Object.values(value).some(one => holds(one, marker));
  }

  return false;
}

/**
 * Counts the pending update as posted when a call posted it. The ticket then
 * holds the update's headlines, findings and action items.
 *
 * @param incident - The incident open in this session, or null.
 * @param input - The input of an MCP call that the agent made.
 * @param status - How the call ended.
 * @returns The incident with the update on its ticket, or null when the call
 *   did not post the update.
 */
export function notePosted(
  incident: Incident | null,
  input: unknown,
  status: Call['status'],
): Incident | null {
  const pending = incident?.pending;
  if (
    !incident ||
    !pending ||
    status !== 'ok' ||
    !holds(input, pending.marker)
  ) {
    return null;
  }
  const {pending: _, ...rest} = incident;

  const parts = {...incident.ticket.parts};
  const posted = {...incident.posted};
  for (const one of pending.parts) {
    parts[one.part] = one.shown;
    posted[one.part] = one.finding;
  }

  return {...rest, ticket: {parts, actions: pending.actions}, posted};
}
