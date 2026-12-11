/**
 * @fileoverview A second reading of the ticket's texts before they are
 * posted. A model that sees nothing of the session reads the texts beside
 * the calls that the findings cite, and lists each sentence that those
 * calls do not show. The writer has lived with its own story; a fresh
 * reader has not. The reading advises: the agent decides what to change.
 */

import type {Call} from '../types';
import {cut} from './log';

/**
 * How much of a cited call the reader reads: the whole of most results, and
 * the start of a very long one, so that one reading stays within reason.
 */
const READER = {lines: Infinity, characters: 40000};

/** A call as the full log keeps it, whole. */
export interface WholeCall {
  event: unknown;
  result: unknown;
}

/** A cited call as the reader reads it. */
export interface Evidence {
  number: number;
  tool: string;
  status: Call['status'];
  input: string;
  result: string;
  /** How many characters of the result the reader does not see. */
  more: number;
}

/**
 * Gives a cited call as the reader reads it: from the full log when it could
 * be read, else from the log entry, which holds only the start of each part.
 *
 * @param call - The call's entry in the incident log.
 * @param whole - The call as the full log keeps it, or undefined when it could
 *   not be read.
 * @returns The call's input and result, and how much of the result is left out.
 */
export function evidenceOf(call: Call, whole?: WholeCall): Evidence {
  const input = whole ? cut(whole.event, READER) : call.event;
  const result = whole ? cut(whole.result, READER) : call.result;

  return {
    number: call.number,
    tool: call.tool,
    status: call.status,
    input: input.text,
    result: result.text,
    more: result.more,
  };
}

/** One sentence that the cited calls do not show, and why. */
export interface Unshown {
  sentence: string;
  why: string;
}

/** The schema that the reader's reply is held to. */
export const READING_SCHEMA = {
  type: 'object',
  properties: {
    unshown: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          sentence: {type: 'string'},
          why: {type: 'string'},
        },
        required: ['sentence', 'why'],
        additionalProperties: false,
      },
    },
  },
  required: ['unshown'],
  additionalProperties: false,
};

/** What the reader is asked to do, the same for every incident. */
const TASK = `You read a data incident's ticket texts before they are posted. Below are the texts, then the calls whose results the texts rest on, with each call's input and its result, as they ran.

Go through the texts sentence by sentence. Read each sentence of the story and the summaries, each labeled line, each table title and each line under "Assessment". For each one, find the result that shows it. List each sentence that states something that no result shows. Look in particular for these.
- a word that stretches a moment over time, such as never, still, since, always, has been or no longer, when each result shows only the moment that it was read;
- a history or a sequence of events, a cause, or how the data came to be as a result shows it;
- a kind of failure, such as a missing file, that no status or reason code in the results shows;
- a time, a date, a duration or a count that no result shows or that differs from a result, and a relation between dates, such as "the day before", that the dates in the results do not bear out;
- a list or a count that the query made itself, such as a series of expected dates, given as what the runs observed;
- who did, approved, will do or saw something, or who owns it.

Do not list a sentence that a result shows, a question, a sentence that says what is not known, or a draft message. Do not list an action item, or a sentence that says who decides or answers an open question. That is how the ticket hands work to the team, not a claim about the data. Under "Assessment", a proposal or a judgment is the writer's own, but list it when it states as observed a fact, a time or a count that no result shows. Do not judge style or wording. A result that ends with "characters not shown" is cut. Do not list a sentence that the part not shown could show. Quote each sentence as it is written. If every sentence is shown, give an empty list.`;

/**
 * Builds what the reader reads.
 *
 * @param texts - The texts to be posted, such as the summary and the update.
 * @param calls - The calls that the incident's findings cite.
 * @returns The reader's prompt.
 */
export function readingPrompt(texts: string[], calls: Evidence[]): string {
  const evidence = calls.map(call =>
    [
      `### Call ${call.number}: ${call.tool}, ${call.status}`,
      'Input:',
      call.input,
      'Result:',
      call.more > 0
        ? `${call.result}\n… ${call.more} characters not shown`
        : call.result,
    ].join('\n'),
  );

  return [
    TASK,
    '## The texts',
    ...texts,
    '## The calls',
    ...(evidence.length > 0 ? evidence : ['No call is cited.']),
  ].join('\n\n');
}

/**
 * Reads the reader's reply.
 *
 * @param reply - The reply's text, JSON held to READING_SCHEMA.
 * @returns The sentences that the calls do not show, or undefined when the
 *   reply cannot be read.
 */
export function unshownIn(reply: string): Unshown[] | undefined {
  try {
    const parsed = JSON.parse(reply) as {unshown?: unknown};

    return Array.isArray(parsed.unshown)
      ? (parsed.unshown as Unshown[]).filter(
          one =>
            typeof one.sentence === 'string' && typeof one.why === 'string',
        )
      : undefined;
  } catch {
    return undefined;
  }
}

/**
 * Writes the reading as a note for the agent, after the composed texts.
 *
 * @param unshown - The sentences that the calls do not show, or undefined
 *   when the reading could not run.
 * @returns The note.
 */
export function readingNote(unshown: Unshown[] | undefined): string {
  if (unshown === undefined) {
    return 'The second reading of the texts against the cited calls could not run. Check each sentence against the calls yourself before you post.';
  }
  if (unshown.length === 0) {
    return 'A second reading of the texts against the cited calls found no sentence that the calls do not show.';
  }

  return [
    'A second reading of the texts against the cited calls found sentences that the calls do not show:',
    ...unshown.map(one => `- "${one.sentence}" ${one.why}`),
    'For each one, record the finding again so that it says what the calls show, write it as an unknown or as your assessment, or keep it if the reading is wrong. Compose again after a change, and post only the texts of the last compose.',
  ].join('\n');
}
