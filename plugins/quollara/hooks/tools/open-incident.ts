/**
 * @fileoverview The tool open_incident. It puts the incident in the pane, as a
 * new incident or one taken up from its ticket. The other tools need an open
 * incident.
 */

import type {
  ActionItem,
  Fact,
  Incident,
  Part,
  TicketPart,
  Tracker,
} from '../../types';
import {
  ACTIONS,
  ALL_STATUSES,
  ANSWERED,
  asRecorded,
  FACTS,
  isTimeZone,
  PART_NAME,
  PARTS,
  STATUSES,
  statusChoice,
} from '../incident';
import {TRACKERS} from '../trackers';

/** The tool's name, description and input schema, as the agent reads them. */
export const OPEN_INCIDENT = {
  name: 'open_incident',
  title: 'Open incident',
  description: [
    'Opens an incident in the incident pane, beside the chat.',
    'Call it first when you start on an incident, and when a new session takes up an incident from its ticket.',
    'Give the tracker, the title, the time zone that the tracker shows times in, and the header facts.',
    'When the ticket already holds updates, give in onTicket each part that the ticket covers, with its headline and status, and the action items that the ticket shows.',
    'The quollara-incident skill gives the procedure.',
  ].join(' '),
  inputSchema: {
    type: 'object',
    properties: {
      tracker: {
        type: 'string',
        enum: Object.keys(TRACKERS),
        description: "The tracker the incident's ticket lives in.",
      },
      title: {
        type: 'string',
        description: 'The incident in a few plain words.',
      },
      timeZone: {
        type: 'string',
        description: 'IANA time zone the tracker shows times in, such as UTC.',
      },
      header: {
        ...FACTS,
        description: 'What identifies the incident, one labeled fact each.',
      },
      onTicket: {
        type: 'object',
        description:
          'What the ticket already holds, when you take the incident up from it.',
        properties: {
          parts: {
            type: 'array',
            description:
              'Each part that the ticket covers, in its summary or in any comment, by an agent or by a person, with its headline and its status as the ticket gives them.',
            items: {
              type: 'object',
              properties: {
                part: {type: 'string', enum: PARTS},
                headline: {type: 'string'},
                status: {type: 'string', enum: ALL_STATUSES},
                waitingOn: {
                  type: 'string',
                  description: 'What the part waits on, when it waits.',
                },
                answer: {
                  type: 'string',
                  description:
                    "The team's answer that resolved, agreed or declined rests on, word for word, as the ticket gives it.",
                },
              },
              required: ['part', 'headline', 'status'],
              additionalProperties: false,
            },
          },
          actions: {
            ...ACTIONS,
            description: 'The action items that the ticket shows.',
          },
        },
        required: ['parts', 'actions'],
        additionalProperties: false,
      },
    },
    required: ['tracker', 'title', 'timeZone', 'header'],
    additionalProperties: false,
  },
} as const;

/** The tool's input, as its schema allows it. */
export interface OpenIncidentInput {
  tracker: Tracker;
  title: string;
  timeZone: string;
  header: Fact[];
  onTicket?: {
    parts: Array<{part: Part} & TicketPart>;
    actions: ActionItem[];
  };
}

/**
 * Opens the incident, or changes the open one. A call that opens it again
 * keeps the findings, the action items and what the ticket holds.
 *
 * @param current - The incident open in this session, or null.
 * @param input - The tool's input.
 * @returns The incident, or an error for the agent when the tracker, the time
 *   zone or a part on the ticket is unknown or has no valid status.
 */
export function openIncident(
  current: Incident | null,
  input: OpenIncidentInput,
): {incident: Incident} | {error: string} {
  if (!(input.tracker in TRACKERS)) {
    return {
      error: `No tracker "${input.tracker}". The trackers are ${Object.keys(TRACKERS).join(', ')}.`,
    };
  }
  if (!isTimeZone(input.timeZone)) {
    return {
      error: `"${input.timeZone}" is no IANA time zone; give an IANA name, such as UTC or Europe/London.`,
    };
  }
  const given = input.onTicket;
  if (given?.parts.some(one => !PARTS.includes(one.part))) {
    return {error: `A part in onTicket is not one of ${PARTS.join(', ')}.`};
  }
  const unstated = given?.parts.find(
    one => !STATUSES[one.part].includes(one.status),
  );
  if (unstated) {
    return {
      error: `Give ${PART_NAME[unstated.part]} in onTicket the status ${statusChoice(unstated.part)}.`,
    };
  }
  const unanswered = given?.parts.find(
    one => ANSWERED.includes(one.status) && !one.answer?.trim(),
  );
  if (unanswered) {
    return {
      error: `Give in onTicket the team's answer that ${PART_NAME[unanswered.part]} ${unanswered.status} rests on, word for word.`,
    };
  }
  const ticket = given
    ? {
        parts: Object.fromEntries(
          given.parts.map(({part, ...shown}) => [part, shown]),
        ),
        actions: given.actions,
      }
    : (current?.ticket ?? {parts: {}, actions: []});

  return {
    incident: {
      tracker: input.tracker,
      title: input.title,
      timeZone: input.timeZone,
      header: input.header,
      ticket,
      // The ticket's action items show until the agent changes them.
      actions: current?.actions ?? given?.actions ?? [],
      findings: current?.findings ?? {},
      posted: current?.posted ?? {},
    },
  };
}

/**
 * Writes what the agent reads once the incident is open, ending with its
 * parts as recorded: from its ticket, or none started.
 *
 * @param incident - The open incident.
 * @returns What the pane shows, what to call next, and the parts.
 */
export function openedText(incident: Incident): string {
  return `The incident pane shows the incident. Record each part with record_finding. ${asRecorded(incident)}`;
}
