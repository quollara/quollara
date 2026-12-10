/**
 * @fileoverview What the tools share: the steps of the data incident loop,
 * the parts of the tools' input schemas, and the reply of a tool that needs an
 * open incident.
 */

import type {ActionState, Incident, Step} from '../types';

/** The steps of the data incident loop, in order. */
export const STEPS: Step[] = [
  'detect',
  'triage',
  'diagnose',
  'resolve',
  'prevent',
  'report',
];

/** Each step's name, as people read it. */
export const STEP_NAME: Record<Step, string> = {
  detect: 'Detect',
  triage: 'Triage',
  diagnose: 'Diagnose',
  resolve: 'Resolve',
  prevent: 'Prevent',
  report: 'Report',
};

/** Each action item state's word, as people read it. */
export const ACTION_STATE_NAME: Record<ActionState, string> = {
  open: 'Open',
  decided: 'Decided',
};

/** The start of each tool's name, as the agent calls it. */
export const TOOL_PREFIX = 'mcp__quollara__';

/** The schema of a fact's value: text, or a time that the pane writes. */
export const VALUE = {
  description:
    'Text, or a time as {"at": "<ISO-8601 instant>"}, which the pane writes in the incident\'s time zone.',
  anyOf: [
    {type: 'string'},
    {
      type: 'object',
      properties: {
        at: {
          type: 'string',
          description: 'An ISO-8601 instant, such as 2000-01-01T00:00:00Z.',
        },
      },
      required: ['at'],
      additionalProperties: false,
    },
  ],
};

/** The schema of a list of labeled facts. */
export const FACTS = {
  type: 'array',
  items: {
    type: 'object',
    properties: {label: {type: 'string'}, value: VALUE},
    required: ['label', 'value'],
    additionalProperties: false,
  },
};

/** The schema of the calls that a fact or a table rests on. */
export const CALLS = {
  type: 'array',
  items: {type: 'integer', minimum: 1},
  description:
    'The numbers of the calls that this rests on, as the incident log numbered them. Give an empty list when no call showed it, such as a cause that is not known yet.',
};

/** The schema of a finding's facts: each one cites the calls it rests on. */
export const CITED_FACTS = {
  type: 'array',
  items: {
    type: 'object',
    properties: {label: {type: 'string'}, value: VALUE, calls: CALLS},
    required: ['label', 'value', 'calls'],
    additionalProperties: false,
  },
};

/** The schema of a list of action items. */
export const ACTIONS = {
  type: 'array',
  items: {
    type: 'object',
    properties: {
      label: {
        type: 'string',
        description:
          'The question or the task, such as "Tell the producer that the file was late?".',
      },
      state: {
        type: 'string',
        enum: ['open', 'decided'],
        description:
          'open while the item waits on the team, decided once the team answers.',
      },
      note: {
        type: 'string',
        description:
          'Where the item stands, in a sentence that stands on its own, such as "The data owner decides." or the team\'s answer. Name what waits, such as the question to the producer, never a step or a comment where it is.',
      },
    },
    required: ['label', 'state', 'note'],
    additionalProperties: false,
  },
};

/** The schema of a row's or a day's tone. */
export const TONE = {
  type: 'string',
  enum: ['good', 'late', 'bad'],
  description:
    "How a delivery went for the data's consumers. good: usable by the agreed time. late: usable, but after the agreed time, such as after a rerun. bad: never usable in the period.",
};

/** The reply of a tool that needs an open incident. */
export const NOT_OPEN =
  'No incident is open. Open it with open_incident first.';

/**
 * Says which calls something rests on, as the pane and the ticket show it.
 *
 * @param calls - The numbers of the calls, in the order the agent gave them.
 * @returns The words, such as "call 4", "calls 4 and 7" or "no call".
 */
export function citing(calls: number[]): string {
  const numbers = [...new Set(calls)].sort((a, b) => a - b).map(String);
  if (numbers.length === 0) {
    return 'no call';
  }
  if (numbers.length === 1) {
    return `call ${numbers[0]}`;
  }

  return `calls ${numbers.slice(0, -1).join(', ')} and ${numbers[numbers.length - 1]}`;
}

/**
 * Gives a step's headline. A finding of this session comes first, then the
 * headline that the ticket already holds.
 *
 * @param incident - The incident that holds the findings and the ticket.
 * @param step - The step whose headline to give.
 * @returns The headline, or undefined when the step has none.
 */
export function headlineOf(incident: Incident, step: Step): string | undefined {
  return incident.findings[step]?.headline ?? incident.ticket.steps[step];
}

/**
 * Tells whether the runtime knows a time zone.
 *
 * @param zone - An IANA time zone name, such as UTC.
 * @returns True when the runtime can write times in the zone.
 */
export function isTimeZone(zone: string): boolean {
  try {
    new Intl.DateTimeFormat('en-US', {timeZone: zone});

    return true;
  } catch {
    return false;
  }
}
