/**
 * @fileoverview What the tools share: the stages and parts of an incident,
 * the statuses of each part, the parts of the tools' input schemas, and the
 * reply of a tool that needs an open incident.
 */

import type {
  ActionState,
  Incident,
  Part,
  Stage,
  Status,
  TicketPart,
} from '../types';

/** The stages of an incident, in order. */
export const STAGES: Stage[] = ['investigate', 'resolve', 'prevent'];

/** The parts that hold a finding, in order. */
export const PARTS: Part[] = ['happened', 'cause', 'resolve', 'prevent'];

/** The stage of each part. */
export const STAGE_OF: Record<Part, Stage> = {
  happened: 'investigate',
  cause: 'investigate',
  resolve: 'resolve',
  prevent: 'prevent',
};

/** Each stage's name, as people read it. */
export const STAGE_NAME: Record<Stage, string> = {
  investigate: 'Investigate',
  resolve: 'Resolve',
  prevent: 'Prevent',
};

/** Each part's name, as people read it. */
export const PART_NAME: Record<Part, string> = {
  happened: 'What happened',
  cause: 'Cause',
  resolve: 'Resolve',
  prevent: 'Prevent',
};

/** The statuses that each part takes, as the agent gives them. */
export const STATUSES: Record<Part, Status[]> = {
  happened: ['done', 'waiting'],
  cause: ['done', 'waiting'],
  resolve: ['waiting', 'passing', 'resolved'],
  prevent: ['proposed', 'agreed', 'declined'],
};

/** Every status, once each. */
export const ALL_STATUSES: Status[] = [
  'done',
  'waiting',
  'passing',
  'resolved',
  'proposed',
  'agreed',
  'declined',
];

/** The statuses that rest on the team's answer: the agent quotes it. */
export const ANSWERED: Status[] = ['resolved', 'agreed', 'declined'];

/** The statuses that end a part: nothing more is asked of it. */
export const ENDED: Status[] = ['done', 'resolved', 'agreed', 'declined'];

/**
 * The parts that each session gives a status before it ends. Prevent starts
 * only when the team or the user starts it.
 */
export const STATED: Part[] = ['happened', 'cause', 'resolve'];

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
    'The numbers of the calls that showed this, as the incident log numbered them. Give one at least. What no call showed is an unknown, or your own reading.',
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
          'Where the item stands, in a sentence that stands on its own, such as "The data owner decides." or the team\'s answer. Name what waits, such as the question to the producer, never a part or a comment where it is.',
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
    "How a delivery went for the data's consumers. good means that a run passed by the agreed time. late means that a run passed, but after the agreed time, such as after a rerun. bad means that no passing run is recorded in the period.",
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
 * Gives a part as the incident shows it: a finding of this session first,
 * then the part as the ticket holds it.
 *
 * @param incident - The incident that holds the findings and the ticket.
 * @param part - The part.
 * @returns The part's headline, status and answer, or undefined when the
 *   part has none, which means that it has not started.
 */
export function shownPart(
  incident: Incident,
  part: Part,
): Partial<TicketPart> | undefined {
  const found = incident.findings[part];
  if (found) {
    return {
      ...(found.headline ? {headline: found.headline} : {}),
      status: found.status,
      ...(found.waitingOn ? {waitingOn: found.waitingOn} : {}),
      ...(found.answer ? {answer: found.answer.quote} : {}),
    };
  }

  return incident.ticket.parts[part];
}

/**
 * Writes a part's status in words, as the agent gave it.
 *
 * @param shown - The part as the incident shows it, or undefined.
 * @returns The words, such as "done", "waits on the producer's answer",
 *   "resolved: “Rerun done, data is fine.”" or "not started".
 */
export function statusWords(shown: Partial<TicketPart> | undefined): string {
  const answer = shown?.answer ? `. The team said “${shown.answer}”` : '';
  switch (shown?.status) {
    case undefined:
      return 'not started';
    case 'done':
      return 'done';
    case 'waiting':
      return shown.waitingOn ? `waits on ${shown.waitingOn}` : 'waits';
    case 'passing':
      return "data passes again, awaiting the team's confirmation";
    case 'resolved':
      return `resolved${answer}`;
    case 'proposed':
      return 'proposed, awaiting the team';
    case 'agreed':
      return `agreed${answer}`;
    case 'declined':
      return `not now${answer}`;
  }
}

/**
 * Writes a stage's status in words. Investigate's comes from its two parts:
 * it is done when both are, and waits when either waits.
 *
 * @param incident - The incident.
 * @param stage - The stage.
 * @returns The words, such as "waits on the producer's answer" or "not
 *   started".
 */
export function stageWords(incident: Incident, stage: Stage): string {
  if (stage !== 'investigate') {
    return statusWords(shownPart(incident, stage));
  }
  const happened = shownPart(incident, 'happened');
  const cause = shownPart(incident, 'cause');
  const waiting = [cause, happened].find(one => one?.status === 'waiting');
  if (waiting) {
    return statusWords(waiting);
  }
  if (happened?.status === 'done' && cause?.status === 'done') {
    return 'done';
  }

  return happened || cause ? 'in progress' : 'not started';
}

/**
 * Tells how far a stage has come, for the pane's marks and progress.
 *
 * @param incident - The incident.
 * @param stage - The stage.
 * @returns ended when nothing more is asked of it, started when it has a
 *   status, and none when it has not started.
 */
export function stageState(
  incident: Incident,
  stage: Stage,
): 'ended' | 'started' | 'none' {
  const statuses = PARTS.filter(one => STAGE_OF[one] === stage).map(
    one => shownPart(incident, one)?.status,
  );
  if (statuses.every(one => one !== undefined && ENDED.includes(one))) {
    return 'ended';
  }

  return statuses.some(one => one !== undefined) ? 'started' : 'none';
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
 * Writes the statuses a part takes as a list, such as "done or waiting".
 *
 * @param part - The part.
 * @returns The statuses, joined with commas and "or".
 */
export function statusChoice(part: Part): string {
  const all = STATUSES[part];

  return `${all.slice(0, -1).join(', ')} or ${all[all.length - 1]}`;
}

/**
 * Writes the parts as the agent recorded them, for the agent to read back.
 *
 * @param incident - The incident.
 * @returns The sentences, such as "The parts stand as you recorded them.
 *   What happened, done. Cause, waits on the producer's answer. Resolve, not
 *   started. Prevent, not started.".
 */
export function asRecorded(incident: Incident): string {
  const parts = PARTS.map(
    one => `${PART_NAME[one]}, ${statusWords(shownPart(incident, one))}.`,
  );

  return `The parts stand as you recorded them. ${parts.join(' ')}`;
}

/**
 * Gives a part's headline. A finding of this session comes first, then the
 * headline that the ticket already holds.
 *
 * @param incident - The incident that holds the findings and the ticket.
 * @param part - The part whose headline to give.
 * @returns The headline, or undefined when the part has none.
 */
export function headlineOf(incident: Incident, part: Part): string | undefined {
  return (
    incident.findings[part]?.headline ?? incident.ticket.parts[part]?.headline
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
