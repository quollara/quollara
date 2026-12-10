/**
 * @fileoverview The tool record_finding. It puts what a step found in the
 * pane. The agent says what it concluded, and the mod keeps what it did
 * (log.ts). So a finding holds no queries, only the numbers of the calls that
 * it rests on.
 */

import type {
  Draft,
  Fact,
  Finding,
  Incident,
  Step,
  Strip,
  Table,
} from '../../types';
import {
  FACTS,
  furthest,
  NOT_OPEN,
  STEP_NAME,
  STEPS,
  TONE,
  VALUE,
} from '../incident';

/** The tool's name, description and input schema, as the agent reads them. */
export const RECORD_FINDING = {
  name: 'record_finding',
  title: 'Record finding',
  description: [
    'Records what one step of the incident loop found, and shows it in the incident pane.',
    'Call it when you finish one of the six steps of the loop. A new finding for a step replaces the old one.',
    'Each MCP call that you make, and each file that you read outside the plugin, gets a number in the incident log, and its result ends with that number.',
    'Give in calls the numbers of the calls that the finding rests on.',
    'It changes only the pane. To put the finding on the ticket, call compose_update.',
    'The quollara-incident skill says what each step finds and how to write it.',
  ].join(' '),
  inputSchema: {
    type: 'object',
    properties: {
      step: {
        type: 'string',
        enum: STEPS,
        description: 'The step this finding belongs to.',
      },
      headline: {
        type: 'string',
        description:
          'What the step found, in a few plain words, such as "the delivery came after the agreed time".',
      },
      summary: {
        type: 'string',
        description:
          'Two or three sentences for someone who reads nothing else of the finding.',
      },
      facts: {
        ...FACTS,
        description:
          'What the step found, one labeled fact each. Say what an identifier shows, such as "the same file as the day before", and leave run ids, digests and versions to the cited calls.',
      },
      tables: {
        type: 'array',
        items: {
          type: 'object',
          properties: {
            title: {type: 'string'},
            columns: {type: 'array', items: {type: 'string'}},
            rows: {
              type: 'array',
              items: {
                type: 'object',
                properties: {
                  cells: {type: 'array', items: VALUE},
                  tone: {
                    ...TONE,
                    description: `${TONE.description} It colours the row's last cell.`,
                  },
                },
                required: ['cells'],
                additionalProperties: false,
              },
            },
          },
          required: ['title', 'columns', 'rows'],
          additionalProperties: false,
        },
      },
      calendar: {
        type: 'object',
        description:
          'For the report step, one month, with each day coloured by how its delivery went.',
        properties: {
          title: {type: 'string'},
          year: {type: 'integer'},
          month: {type: 'integer', minimum: 1, maximum: 12},
          days: {
            type: 'array',
            items: TONE,
            description:
              'How the delivery of each day went, one per day of the month, from the 1st.',
          },
          notes: FACTS,
        },
        required: ['title', 'year', 'month', 'days', 'notes'],
        additionalProperties: false,
      },
      meaning: {
        type: 'string',
        description: 'What the finding means for the people who use the data.',
      },
      next: {
        type: 'string',
        description:
          'The next step and what it will do, such as "Resolve: look for a later run that passed".',
      },
      drafts: {
        type: 'array',
        description:
          'Messages for the team to send, such as a question for the producer. Give a draft once, with the step that needs it. To change it later, give it again with the same title.',
        items: {
          type: 'object',
          properties: {
            title: {
              type: 'string',
              description:
                'What the message is, such as "Question for the producer".',
            },
            text: {type: 'string', description: 'The message, ready to send.'},
          },
          required: ['title', 'text'],
          additionalProperties: false,
        },
      },
      done: {
        type: 'boolean',
        description:
          "Whether the finding answers the step's question. Give false while the step waits, such as Resolve while no run of the delivery has passed. The incident then stays at this step, and a later step can start. Leave it out when the step is done.",
      },
      calls: {
        type: 'array',
        items: {type: 'integer', minimum: 1},
        description:
          'The numbers of the calls this finding rests on, as the incident log numbered them.',
      },
    },
    required: ['step', 'headline', 'summary', 'facts'],
    additionalProperties: false,
  },
} as const;

/** The tool's input, as its schema allows it. */
export interface RecordFindingInput {
  step: Step;
  headline?: string;
  summary?: string;
  facts: Fact[];
  tables?: Table[];
  calendar?: Strip;
  meaning?: string;
  next?: string;
  drafts?: Draft[];
  done?: boolean;
  calls?: number[];
}

/**
 * Puts a step's finding in the incident, in place of the step's earlier
 * finding. The incident stays at the earliest step whose finding waits.
 * Without one, it moves to the step when the step is further than the
 * current one.
 *
 * @param incident - The incident open in this session, or null.
 * @param input - The tool's input.
 * @returns The incident with the finding, or an error for the agent.
 */
export function recordFinding(
  incident: Incident | null,
  input: RecordFindingInput,
): {incident: Incident} | {error: string} {
  if (!incident) {
    return {error: NOT_OPEN};
  }
  if (!STEPS.includes(input.step)) {
    return {
      error: `No step "${input.step}". The steps are ${STEPS.join(', ')}.`,
    };
  }
  if (!Array.isArray(input.facts)) {
    return {error: 'Give `facts`, the labeled facts the step found.'};
  }
  const finding: Finding = {
    ...(input.headline ? {headline: input.headline} : {}),
    ...(input.summary ? {summary: input.summary} : {}),
    facts: input.facts,
    ...(input.tables ? {tables: input.tables} : {}),
    ...(input.calendar ? {strip: input.calendar} : {}),
    ...(input.meaning ? {meaning: input.meaning} : {}),
    ...(input.next ? {next: input.next} : {}),
    ...(input.drafts && input.drafts.length > 0 ? {drafts: input.drafts} : {}),
    ...(input.done === false ? {done: false as const} : {}),
  };
  const findings = {...incident.findings, [input.step]: finding};
  const started = Object.keys(findings) as Step[];
  const waiting = STEPS.find(one => findings[one]?.done === false);

  return {
    incident: {
      ...incident,
      // A step that waits holds the incident. Otherwise the step moves
      // forward only: a finding for an earlier step corrects it.
      step: waiting ?? furthest([incident.step, ...started]),
      findings,
    },
  };
}

/**
 * Writes what the agent reads after a finding is recorded.
 *
 * @param incident - The incident with the finding.
 * @param step - The step of the finding.
 * @returns Where the finding shows, and what to call to post it.
 */
export function recorded(incident: Incident, step: Step): string {
  const at = STEPS.indexOf(incident.step);
  const i = STEPS.indexOf(step);
  const where =
    i < at
      ? ` This corrects ${STEP_NAME[step]}; the incident stays at ${STEP_NAME[incident.step]}.`
      : i > at
        ? ` ${STEP_NAME[incident.step]} waits, so the incident stays at ${STEP_NAME[incident.step]}.`
        : '';

  return `Recorded in the incident pane under ${STEP_NAME[step]}.${where} Keep the ticket's summary current with compose_update.`;
}
