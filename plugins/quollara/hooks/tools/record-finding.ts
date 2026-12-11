/**
 * @fileoverview The tool record_finding. It puts what a step found in the
 * pane. The agent says what it concluded, and the mod keeps what it did
 * (log.ts). So a finding holds no queries: each fact and table holds only
 * the numbers of the calls that it rests on.
 */

import type {
  Draft,
  Fact,
  Finding,
  Incident,
  Status,
  Step,
  Strip,
  Table,
  Unknown,
} from '../../types';
import {
  asRecorded,
  CALLS,
  CITED_FACTS,
  FACTS,
  NOT_OPEN,
  STATUSES,
  STEP_NAME,
  STEPS,
  TONE,
  UNKNOWNS,
  VALUE,
} from '../incident';

/** The tool's name, description and input schema, as the agent reads them. */
export const RECORD_FINDING = {
  name: 'record_finding',
  title: 'Record finding',
  description: [
    'Records what one step of the incident loop found, and shows it in the incident pane.',
    'Call it when a step is done, or when it waits. A new finding for a step replaces the old one.',
    'Each MCP call that you make, and each file that you read outside the plugin, gets a number in the incident log, and its result ends with that number.',
    'A finding holds three kinds of statement. facts: what a call showed, each with the numbers of the calls that showed it. unknowns: the questions that no call answered. assessment: your own reading or proposal.',
    "Give in status whether the step is done or waits, and in waitingOn what it waits on. The pane and the ticket show each step's status as you give it.",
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
        ...CITED_FACTS,
        description:
          'What calls showed, one labeled fact each, with the calls that showed it. Say what an identifier shows, such as "the same file as the day before", and leave run ids, digests and versions to the cited calls.',
      },
      unknowns: UNKNOWNS,
      assessment: {
        ...FACTS,
        description:
          'Your own reading or proposal, one labeled line each, such as what the finding means for the consumers, what a change assumes, or what it would not catch.',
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
            calls: CALLS,
          },
          required: ['title', 'columns', 'rows', 'calls'],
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
          notes: CITED_FACTS,
        },
        required: ['title', 'year', 'month', 'days', 'notes'],
        additionalProperties: false,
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
      status: {
        type: 'string',
        enum: STATUSES,
        description:
          "done when the step has answered its question. waiting while it waits, such as on the team's answer or on a passing run.",
      },
      waitingOn: {
        type: 'string',
        description:
          'What the step waits on, in a few words that follow "waits on", such as "the producer\'s answer on why the file was late". Give it when status is waiting.',
      },
    },
    required: ['step', 'status', 'headline', 'summary', 'facts'],
    additionalProperties: false,
  },
} as const;

/** The tool's input, as its schema allows it. */
export interface RecordFindingInput {
  step: Step;
  headline?: string;
  summary?: string;
  status: Status;
  waitingOn?: string;
  facts: Fact[];
  unknowns?: Unknown[];
  assessment?: Fact[];
  tables?: Table[];
  calendar?: Strip;
  drafts?: Draft[];
}

/**
 * Gives the calls that a finding cites: those of its facts, its tables and
 * its calendar's notes.
 *
 * @param input - The tool's input.
 * @returns The numbers of the calls, each once, in order.
 */
export function citedCalls(input: RecordFindingInput): number[] {
  const all = [
    ...input.facts,
    ...(input.tables ?? []),
    ...(input.calendar?.notes ?? []),
  ].flatMap(one => one.calls ?? []);

  return [...new Set(all)].sort((a, b) => a - b);
}

/**
 * Puts a step's finding in the incident, in place of the step's earlier
 * finding, with the status that the agent gives. A fact, a table or a note
 * must cite a call: what no call showed belongs in unknowns or assessment.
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
  if (!STATUSES.includes(input.status)) {
    return {error: 'Give in status done or waiting.'};
  }
  if (input.status === 'waiting' && !input.waitingOn?.trim()) {
    return {error: 'Give in waitingOn what the step waits on.'};
  }
  if (!Array.isArray(input.facts)) {
    return {error: 'Give `facts`, the labeled facts the step found.'};
  }
  const uncited = [
    ...input.facts,
    ...(input.tables ?? []).map(one => ({...one, label: one.title})),
    ...(input.calendar?.notes ?? []),
  ].filter(one => !one.calls || one.calls.length === 0);
  if (uncited.length > 0) {
    return {
      error: `Give the calls that showed ${uncited.map(one => `"${one.label}"`).join(', ')}. What no call showed is an unknown, or your own reading in assessment.`,
    };
  }
  const finding: Finding = {
    ...(input.headline ? {headline: input.headline} : {}),
    ...(input.summary ? {summary: input.summary} : {}),
    status: input.status,
    ...(input.status === 'waiting' && input.waitingOn
      ? {waitingOn: input.waitingOn.trim()}
      : {}),
    facts: input.facts,
    ...(input.unknowns && input.unknowns.length > 0
      ? {unknowns: input.unknowns}
      : {}),
    ...(input.assessment && input.assessment.length > 0
      ? {assessment: input.assessment}
      : {}),
    ...(input.tables ? {tables: input.tables} : {}),
    ...(input.calendar ? {strip: input.calendar} : {}),
    ...(input.drafts && input.drafts.length > 0 ? {drafts: input.drafts} : {}),
  };

  return {
    incident: {
      ...incident,
      findings: {...incident.findings, [input.step]: finding},
    },
  };
}

/**
 * Writes what the agent reads after a finding is recorded: where it shows,
 * then the steps as the agent recorded them.
 *
 * @param incident - The incident with the finding.
 * @param step - The step of the finding.
 * @returns What was recorded, what to call to post it, and the steps as
 *   recorded.
 */
export function recorded(incident: Incident, step: Step): string {
  return `Recorded in the incident pane under ${STEP_NAME[step]}. Keep the ticket's summary current with compose_update. ${asRecorded(incident)}`;
}
