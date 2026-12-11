/**
 * @fileoverview What the tools share: the steps of the data incident loop,
 * the parts of the tools' input schemas, and the reply of a tool that needs an
 * open incident.
 */

import type {ActionState, Incident, Status, Step, TicketStep} from '../types';

/** The steps of the data incident loop, in order. */
export const STEPS: Step[] = [
  'detect',
  'triage',
  'diagnose',
  'resolve',
  'prevent',
  'report',
];

/** The statuses of a step, as the agent gives them. */
export const STATUSES: Status[] = ['done', 'waiting'];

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
    'Text, a time as {"at": "<ISO-8601 instant>"}, or the time between two instants as {"from": "<ISO-8601 instant>", "to": "<ISO-8601 instant>"}. The mod writes each time in the incident\'s time zone, and computes the duration.',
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
    {
      type: 'object',
      properties: {
        from: {type: 'string', description: 'The earlier ISO-8601 instant.'},
        to: {type: 'string', description: 'The later ISO-8601 instant.'},
      },
      required: ['from', 'to'],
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
  minItems: 1,
  description:
    'The numbers of the calls that showed this, as the incident log numbered them. Give one at least: what no call showed is an unknown, or your own reading.',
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

/** The schema of a finding's unknowns. */
export const UNKNOWNS = {
  type: 'array',
  description:
    'The questions that no call answered, such as why a producer was late. Each says who can answer it.',
  items: {
    type: 'object',
    properties: {
      question: {type: 'string', description: 'The question, as a question.'},
      whoCanAnswer: {
        type: 'string',
        description: 'Who can answer it, such as "the producer".',
      },
    },
    required: ['question', 'whoCanAnswer'],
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
    "How a delivery went for the data's consumers. good: a run passed by the agreed time. late: a run passed, but after the agreed time, such as after a rerun. bad: no passing run is recorded in the period.",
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
 * Gives a step as the incident shows it: a finding of this session first,
 * then the step as the ticket holds it.
 *
 * @param incident - The incident that holds the findings and the ticket.
 * @param step - The step.
 * @returns The step's headline and status, or undefined when the step has
 *   none, which means that it has not started.
 */
export function shownStep(
  incident: Incident,
  step: Step,
): Partial<TicketStep> | undefined {
  const found = incident.findings[step];
  if (found) {
    return {
      ...(found.headline ? {headline: found.headline} : {}),
      status: found.status,
      ...(found.waitingOn ? {waitingOn: found.waitingOn} : {}),
    };
  }

  return incident.ticket.steps[step];
}

/**
 * Writes a step's status in words, as the agent gave it.
 *
 * @param shown - The step as the incident shows it, or undefined.
 * @returns The words, such as "done", "waits on the producer's answer" or
 *   "not started".
 */
export function statusWords(shown: Partial<TicketStep> | undefined): string {
  if (!shown?.status) {
    return 'not started';
  }
  if (shown.status === 'done') {
    return 'done';
  }

  return shown.waitingOn ? `waits on ${shown.waitingOn}` : 'waits';
}

/**
 * Writes who can answer a question, as a sentence.
 *
 * @param who - Who can answer it, such as "the producer".
 * @returns The sentence, such as "The producer can answer.".
 */
export function canAnswer(who: string): string {
  const trimmed = who.trim();

  return `${trimmed.charAt(0).toUpperCase()}${trimmed.slice(1)} can answer.`;
}

/**
 * Writes the steps as the agent recorded them, for the agent to read back.
 *
 * @param incident - The incident.
 * @returns The sentence, such as "As you recorded it: Detect done. Triage
 *   waits on the producer's answer. Diagnose not started. …".
 */
export function asRecorded(incident: Incident): string {
  const parts = STEPS.map(
    one => `${STEP_NAME[one]} ${statusWords(shownStep(incident, one))}.`,
  );

  return `As you recorded it: ${parts.join(' ')}`;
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
  return (
    incident.findings[step]?.headline ?? incident.ticket.steps[step]?.headline
  );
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
