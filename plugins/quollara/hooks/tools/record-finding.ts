/**
 * @fileoverview The tool record_finding. It puts what a part of the incident
 * found in the pane, with where the part stands. The agent says what it concluded, and the mod keeps what it did
 * (log.ts). So a finding holds no queries: each fact and table holds only
 * the numbers of the calls that it rests on.
 */

import type {
  Draft,
  Fact,
  Finding,
  Incident,
  Part,
  Status,
  Table,
  TeamAnswer,
  Unknown,
} from '../../types';
import {
  ALL_STATUSES,
  ANSWERED,
  asRecorded,
  CALLS,
  CITED_FACTS,
  FACTS,
  NOT_OPEN,
  PART_NAME,
  PARTS,
  STATUSES,
  statusChoice,
  TONE,
  UNKNOWNS,
  VALUE,
} from '../incident';

/** The tool's name, description and input schema, as the agent reads them. */
export const RECORD_FINDING = {
  name: 'record_finding',
  title: 'Record finding',
  description: [
    'Records what one part of the incident found, and where it stands, and shows it in the incident pane.',
    'The parts are happened, cause, resolve and prevent. happened names the kind of failure, what it affects, and who owns the fix.',
    'Call it when a part is done or its status changes. A new finding for a part replaces the old one.',
    'Each MCP call that you make, and each file that you read outside the plugin, gets a number in the incident log, and its result ends with that number.',
    'A finding holds three kinds of statement. Give in facts what a call showed, each with the numbers of the calls that showed it. Give in unknowns the questions that no call answered. Give in assessment your own reading or proposal.',
    "Give in status where the part stands, and in waitingOn what it waits on. Resolved, agreed and declined rest on the team. For them, give the team's answer in answer, quoted word for word, with the call that read it.",
    "The pane and the ticket show each part's status as you give it.",
    'It changes only the pane. To put the finding on the ticket, call compose_update.',
    'The quollara-incident and quollara-prevent skills say what each part finds and how to write it.',
  ].join(' '),
  inputSchema: {
    type: 'object',
    properties: {
      part: {
        type: 'string',
        enum: PARTS,
        description:
          'The part this finding belongs to, which is happened, cause, resolve or prevent.',
      },
      headline: {
        type: 'string',
        description:
          'What the part found, in a few plain words, such as "the delivery came after the agreed time".',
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
      drafts: {
        type: 'array',
        description:
          'Messages for the team to send, such as a question for the producer. Give a draft once, with the part that needs it. To change it later, give it again with the same title.',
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
        enum: ALL_STATUSES,
        description: [
          'Give happened and cause done when the part has answered its question, and waiting while it waits on someone.',
          "Give resolve waiting while the team's action that restores the data is open, passing when a later run of the same delivery passed, and resolved when the team confirms.",
          'Give prevent proposed while the team weighs the change, and agreed or declined once the team answers.',
        ].join(' '),
      },
      waitingOn: {
        type: 'string',
        description:
          'What the part waits on, in a few words that follow "waits on", such as "the producer\'s answer on why the file was late". Give it when status is waiting.',
      },
      answer: {
        type: 'object',
        description:
          "The team's answer that resolved, agreed or declined rests on. Give it for those three statuses only.",
        properties: {
          quote: {
            type: 'string',
            description:
              'The answer, word for word, as the call that read it shows it.',
          },
          calls: {
            ...CALLS,
            description: 'The numbers of the calls that read the answer.',
          },
        },
        required: ['quote', 'calls'],
        additionalProperties: false,
      },
    },
    required: ['part', 'status', 'headline', 'summary', 'facts'],
    additionalProperties: false,
  },
} as const;

/** The tool's input, as its schema allows it. */
export interface RecordFindingInput {
  part: Part;
  headline?: string;
  summary?: string;
  status: Status;
  waitingOn?: string;
  answer?: TeamAnswer;
  facts: Fact[];
  unknowns?: Unknown[];
  assessment?: Fact[];
  tables?: Table[];
  drafts?: Draft[];
}

/**
 * Gives the calls that a finding cites: those of its facts, its tables and
 * the team's answer.
 *
 * @param input - The tool's input.
 * @returns The numbers of the calls, each once, in order.
 */
export function citedCalls(input: RecordFindingInput): number[] {
  const all = [
    ...input.facts,
    ...(input.tables ?? []),
    ...(input.answer ? [input.answer] : []),
  ].flatMap(one => one.calls ?? []);

  return [...new Set(all)].sort((a, b) => a - b);
}

/**
 * Puts a part's finding in the incident, in place of the part's earlier
 * finding, with the status that the agent gives. A fact or a table must cite
 * a call: what no call showed belongs in unknowns or assessment. A status
 * that rests on the team needs the team's answer, quoted.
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
  if (!PARTS.includes(input.part)) {
    return {
      error: `No part "${input.part}". The parts are happened, cause, resolve and prevent.`,
    };
  }
  const allowed = STATUSES[input.part];
  if (!allowed.includes(input.status)) {
    return {
      error: `Give ${PART_NAME[input.part]} the status ${statusChoice(input.part)}.`,
    };
  }
  if (input.status === 'waiting' && !input.waitingOn?.trim()) {
    return {error: 'Give in waitingOn what the part waits on.'};
  }
  const isAnswered = ANSWERED.includes(input.status);
  if (isAnswered && !input.answer?.quote.trim()) {
    return {
      error: `${input.status} rests on the team. Give in answer the team's answer, word for word, with the call that read it. Until the team answers, keep the status that the evidence shows.`,
    };
  }
  if (!isAnswered && input.answer) {
    return {
      error: 'Give answer only with resolved, agreed or declined.',
    };
  }
  if (!Array.isArray(input.facts)) {
    return {error: 'Give `facts`, the labeled facts the part found.'};
  }
  const uncited = [
    ...input.facts,
    ...(input.tables ?? []).map(one => ({...one, label: one.title})),
    ...(input.answer ? [{...input.answer, label: "the team's answer"}] : []),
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
    ...(input.answer
      ? {answer: {...input.answer, quote: input.answer.quote.trim()}}
      : {}),
    facts: input.facts,
    ...(input.unknowns && input.unknowns.length > 0
      ? {unknowns: input.unknowns}
      : {}),
    ...(input.assessment && input.assessment.length > 0
      ? {assessment: input.assessment}
      : {}),
    ...(input.tables ? {tables: input.tables} : {}),
    ...(input.drafts && input.drafts.length > 0 ? {drafts: input.drafts} : {}),
  };

  return {
    incident: {
      ...incident,
      findings: {...incident.findings, [input.part]: finding},
    },
  };
}

/**
 * Writes what the agent reads after a finding is recorded: where it shows,
 * then the parts as the agent recorded them.
 *
 * @param incident - The incident with the finding.
 * @param part - The part of the finding.
 * @returns What was recorded, what to call to post it, and the parts as
 *   recorded.
 */
export function recorded(incident: Incident, part: Part): string {
  return `Recorded in the incident pane under ${PART_NAME[part]}. Keep the ticket's summary current with compose_update. ${asRecorded(incident)}`;
}

/**
 * Tells whether a call's result shows a quote, word for word. Spaces and line
 * breaks count as one space, and text inside JSON in the result counts too.
 *
 * @param quote - The quote.
 * @param result - A call's result, at any depth.
 * @returns True when a text in the result holds the quote.
 */
export function showsQuote(quote: string, result: unknown): boolean {
  const flat = (text: string) => text.replace(/\s+/g, ' ').trim();
  const wanted = flat(quote);

  return texts(result).some(text => flat(text).includes(wanted));
}

/**
 * Gives every text in a value, and the texts of any JSON that a text holds.
 *
 * @param value - A value, at any depth.
 * @returns The texts.
 */
function texts(value: unknown): string[] {
  if (typeof value === 'string') {
    try {
      const inner: unknown = JSON.parse(value);

      return typeof inner === 'object' && inner !== null
        ? [value, ...texts(inner)]
        : [value];
    } catch {
      return [value];
    }
  }
  if (Array.isArray(value)) {
    return value.flatMap(texts);
  }
  if (value && typeof value === 'object') {
    return Object.values(value).flatMap(texts);
  }

  return [];
}
