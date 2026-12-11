/**
 * @fileoverview The incident log: the agent's MCP calls, each kept raw as
 * the hook received it and as it resolved. The pane shows each part cut
 * short. The full log keeps it whole, one file per call.
 */

import type {Call, Cut, Part} from '../types';

/** How much of a value a reader sees: at most so many lines and characters. */
interface Limits {
  lines: number;
  characters: number;
}

/** The pane shows a short start of each part of a call. */
const PANE: Limits = {lines: 20, characters: 1500};

/**
 * The ticket shows a call's arguments whole, such as a long query, up to a
 * size that keeps an update with many calls within a comment's size.
 */
const TICKET: Limits = {lines: Infinity, characters: 4000};

/**
 * Writes a value as indented JSON, cut to what the pane shows.
 *
 * @param value - The raw value.
 * @param limits - How much to keep; the pane's limits when not given.
 * @returns The first lines of the JSON, and how many characters were left out.
 */
export function cut(value: unknown, limits: Limits = PANE): Cut {
  const whole = json(value);
  const lines = whole.split('\n').slice(0, limits.lines).join('\n');
  const text =
    lines.length > limits.characters
      ? lines.slice(0, limits.characters)
      : lines;

  return {text, more: whole.length - text.length};
}

/**
 * Writes a value as indented JSON. A value that JSON cannot hold, such as a
 * function, is written as text.
 *
 * @param value - The raw value.
 * @returns The JSON text.
 */
export function json(value: unknown): string {
  try {
    // JSON.stringify gives undefined for a function or undefined.
    const text = JSON.stringify(value, null, 2) as string | undefined;
    return text ?? String(value);
  } catch {
    return String(value);
  }
}

/**
 * Tells how a call ended, from what it resolved to.
 *
 * @param result - What the call resolved to.
 * @returns refused when a hook denied the call, error when the tool failed,
 *   else ok.
 */
export function statusOf(result: unknown): Call['status'] {
  if (result && typeof result === 'object') {
    if ('deny' in result && typeof result.deny === 'string') {
      return 'refused';
    }
    if ('isError' in result && result.isError === true) {
      return 'error';
    }
  }

  return 'ok';
}

/**
 * Writes the line that the agent reads after a call's result. It gives the
 * call's number, for the agent to cite in a finding.
 *
 * @param number - The call's number in the incident log.
 * @returns The line.
 */
export function note(number: number): string {
  return `Incident log: call ${number}. Give this number in the calls of each fact or table of record_finding that rests on this call.`;
}

/**
 * Marks the calls that a part's finding rests on. The marks replace the ones
 * that the part's earlier finding made.
 *
 * @param calls - The incident log.
 * @param part - The part of the finding.
 * @param numbers - The numbers of the calls that the finding cites.
 * @returns The log with the marks, or an error for the agent when a number is
 *   not in the log.
 */
export function cite(
  calls: Call[],
  part: Part,
  numbers: number[],
): {calls: Call[]} | {error: string} {
  const unknown = numbers.filter(
    number => !calls.some(call => call.number === number),
  );
  if (unknown.length > 0) {
    const range =
      calls.length > 0 ? `calls 1 to ${calls.length}` : 'no calls yet';

    return {
      error: `No call ${unknown.join(', ')} in the incident log. It has ${range}.`,
    };
  }

  return {
    calls: calls.map(call => {
      const others = call.cited.filter(one => one !== part);

      return {
        ...call,
        cited: numbers.includes(call.number) ? [...others, part] : others,
      };
    }),
  };
}

/**
 * Reads the `hide` option. Each item is a text to hide. An item written as
 * `text=shown as` shows other text in its place; any other item shows dots.
 *
 * @param option - The option's value, with the items separated by commas.
 * @returns The texts to hide, each with what shows in its place.
 */
export function hidden(option: string): Array<[string, string]> {
  return option
    .split(',')
    .map(item => item.trim())
    .filter(item => item.length > 0)
    .map(item => {
      const at = item.indexOf('=');

      return at > 0
        ? [item.slice(0, at).trim(), item.slice(at + 1).trim()]
        : [item, '••••'];
    });
}

/**
 * Hides texts everywhere in a value that the pane draws.
 *
 * @param value - A JSON value, such as the incident or the log.
 * @param texts - The texts to hide, each with what shows in its place.
 * @returns A copy of the value with each text replaced.
 */
export function hide<T>(value: T, texts: Array<[string, string]>): T {
  if (texts.length === 0) {
    return value;
  }
  const walk = (one: unknown): unknown => {
    if (typeof one === 'string') {
      return texts.reduce(
        (text, [find, put]) => text.split(find).join(put),
        one,
      );
    }
    if (Array.isArray(one)) {
      return one.map(walk);
    }
    if (one && typeof one === 'object') {
      return Object.fromEntries(
        Object.entries(one).map(([key, item]) => [key, walk(item)]),
      );
    }

    return one;
  };

  return walk(value) as T;
}

/**
 * Names the file that holds one call's full log. The names sort by time.
 *
 * @param folder - The session's log folder.
 * @param call - The call.
 * @returns The file's path.
 */
export function logFile(
  folder: string,
  call: Pick<Call, 'started' | 'id'>,
): string {
  return `${folder}/${call.started.replace(/[:.]/g, '-')}_${call.id}.json`;
}

/** One call as the hook saw it: an MCP call, or a file read. */
export interface SeenCall {
  /** The event as the hook received it. */
  event: {tool: string; tool_use_id: string};
  /** What the call resolved to. */
  result: unknown;
  /** When the call started, as an ISO-8601 instant. */
  started: string;
  /** When the call ended, as an ISO-8601 instant. */
  ended: string;
  /** The session's workspace folder, when the hook knows it. */
  workspace?: string;
}

/**
 * Writes a file read's path as the ticket shows it: relative to the
 * workspace, or else its folder and name. The ticket never shows the
 * machine's own folders, such as a home folder.
 *
 * @param event - The call, as the hook received it.
 * @param workspace - The session's workspace folder.
 * @returns The event, with its path shortened when it names a file.
 */
export function shownOnTicket(
  event: SeenCall['event'] & {file_path?: unknown},
  workspace?: string,
): SeenCall['event'] {
  const path = event.file_path;
  if (typeof path !== 'string') {
    return event;
  }
  const shown =
    workspace && path.startsWith(`${workspace}/`)
      ? path.slice(workspace.length + 1)
      : path.split('/').slice(-2).join('/');

  return {...event, file_path: shown} as SeenCall['event'];
}

/**
 * Writes a call's entry for the incident log. A finding cites it later by its
 * number.
 *
 * @param seen - The call.
 * @param number - The call's number, given when the call started.
 * @returns The entry, cited by no part.
 */
export function callOf(seen: SeenCall, number: number): Call {
  return {
    number,
    cited: [],
    id: seen.event.tool_use_id,
    tool: seen.event.tool,
    started: seen.started,
    ended: seen.ended,
    status: statusOf(seen.result),
    event: cut(seen.event),
    arguments: cut(shownOnTicket(seen.event, seen.workspace), TICKET),
    result: cut(seen.result),
  };
}
