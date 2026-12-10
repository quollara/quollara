/**
 * @fileoverview The tool open_incident. It puts the incident in the pane, as a
 * new incident or one taken up from its ticket. The other tools need an open
 * incident.
 */

import type {ActionItem, Fact, Incident, Step, Tracker} from '../../types';
import {ACTIONS, FACTS, isTimeZone, STEPS} from '../incident';
import {TRACKERS} from '../trackers';

/** The tool's name, description and input schema, as the agent reads them. */
export const OPEN_INCIDENT = {
  name: 'open_incident',
  title: 'Open incident',
  description: [
    'Opens an incident in the incident pane, beside the chat.',
    'Call it first when you start on an incident, and when a new session takes up an incident from its ticket.',
    'Give the tracker, the title, the time zone that the tracker shows times in, and the header facts.',
    'When the ticket already holds updates, give in onTicket the step that the ticket shows the incident at, the steps that the updates cover, and the action items that the ticket shows.',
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
          at: {
            type: 'string',
            enum: STEPS,
            description:
              'The step that the ticket shows the incident at, such as in its summary\'s "Where it is".',
          },
          steps: {
            type: 'array',
            description:
              'Each step that the ticket covers, in its summary or in any comment, by an agent or by a person, with its headline as the ticket gives it.',
            items: {
              type: 'object',
              properties: {
                step: {type: 'string', enum: STEPS},
                headline: {type: 'string'},
              },
              required: ['step', 'headline'],
              additionalProperties: false,
            },
          },
          actions: {
            ...ACTIONS,
            description: 'The action items that the ticket shows.',
          },
        },
        required: ['at', 'steps', 'actions'],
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
    at: Step;
    steps: Array<{step: Step; headline: string}>;
    actions: ActionItem[];
  };
}

/**
 * Opens the incident, or changes the open one. A call that opens it again
 * keeps the findings, the action items and what the ticket holds. The
 * incident is at the step that the ticket shows, or else where it was.
 *
 * @param current - The incident open in this session, or null.
 * @param input - The tool's input.
 * @returns The incident, or an error for the agent when the tracker, the time
 *   zone or a step on the ticket is unknown.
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
  if (
    given &&
    [given.at, ...given.steps.map(one => one.step)].some(
      one => !STEPS.includes(one),
    )
  ) {
    return {error: `A step in onTicket is not one of ${STEPS.join(', ')}.`};
  }
  const ticket = given
    ? {
        steps: Object.fromEntries(
          given.steps.map(one => [one.step, one.headline]),
        ),
        actions: given.actions,
      }
    : (current?.ticket ?? {steps: {}, actions: []});

  return {
    incident: {
      tracker: input.tracker,
      title: input.title,
      timeZone: input.timeZone,
      header: input.header,
      ticket,
      step: given?.at ?? current?.step ?? 'detect',
      // The ticket's action items show until the agent changes them.
      actions: current?.actions ?? given?.actions ?? [],
      findings: current?.findings ?? {},
      posted: current?.posted ?? {},
    },
  };
}
