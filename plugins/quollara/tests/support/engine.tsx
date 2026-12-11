/**
 * @fileoverview What the plugin's tests share: an engine that stands for a
 * session, stand-ins for the MCP servers of
 * the records and the tracker, and the calls a
 * test makes as the agent.
 */

import type {On} from 'claude-code';
import type {TestBody} from 'claude-code/testing';

import type {Incident} from '../../types';

/** The engine a test holds. */
export type Engine = Parameters<TestBody>[0];

export const PANE = {
  plugin: 'quollara',
  component: 'Pane',
  requestId: 'incident',
  props: {
    title: 'Quollara incident',
    isFocused: false,
    bodyColumns: 90,
    placement: 'dock',
    scroll: {offset: 0, bodyRows: 200},
    view: {},
  },
} as const;

export const QUERY_TOOL = 'mcp__records__query';

/** The 1 January incident, as an agent opens it. */
export const OPENED = {
  tracker: 'github',
  title: 'Daily file for 1 January arrived late',
  timeZone: 'UTC',
  header: [
    {label: 'Opened by', value: 'A consumer of the data'},
    {label: 'Opened on', value: {at: '2000-01-02T10:02:00Z'}},
  ],
};

/** What happened, as an agent records it before it cites any call. */
export const HAPPENED = {
  part: 'happened',
  status: 'done',
  headline: 'one late file, no bad data',
  summary: 'The file for 1 January arrived late. Nothing else was hit.',
  facts: [],
};

/** The fact that what happened rests on, without its calls. */
export const DELIVERIES_HIT = {
  label: 'Deliveries hit',
  value: '1 (the file for 1 January)',
};

/**
 * What happened, with its fact resting on the calls given.
 *
 * @param calls - The numbers of the calls that the fact cites.
 */
export function happenedCiting(calls: number[]) {
  return {...HAPPENED, facts: [{...DELIVERIES_HIT, calls}]};
}

export const STORY = 'The 1 January file arrived late; the data was complete.';

/**
 * The slash command as the person types it in the terminal.
 *
 * @param args
 */
export function typed(args: string) {
  return {
    command: 'incident',
    args,
    origin: {kind: 'composer' as const},
    presentation: {isFullscreen: true, columns: 160},
  };
}

/**
 * Answers what the engine would, beneath the mod.
 *
 * @param on
 * @param written
 */
export function engine(on: On, written: string[] = []) {
  // A clock that moves half a second each time it is read, from 8:23 PM UTC.
  let now = Date.parse('2000-01-03T20:23:39Z');
  on('clock.now', () => {
    now += 500;

    return {value: now};
  });
  on('command.register', () => ({value: {command: 'incident'}}));
  on('tool.register', (_, e) => ({value: {tool: `mcp__quollara__${e.name}`}}));
  on('ui.open', () => ({value: {isPlaced: true}}));
  on('process.hookEnv', () => ({
    value: {
      CLAUDE_PLUGIN_ROOT: '/plugins/quollara',
      CLAUDE_PROJECT_DIR: '/work',
      CLAUDE_PLUGIN_DATA: '/data/quollara',
      CLAUDE_CODE_SESSION_ID: 'session-1',
    },
  }));
  const files = new Map<string, string>();
  on('fs.write', (_, e) => {
    written.push(e.path);
    files.set(e.path, e.text);

    return {value: undefined};
  });
  on('fs.read', (_, e) => {
    const text = files.get(e.path);
    if (text === undefined) {
      throw new Error(`ENOENT: ${e.path}`);
    }

    return {value: text};
  });
  on('session.start', (_, e) => ({cwd: e.cwd}));
  // A turn ends with no settings hook beneath the mod.
  on('classic.Stop', () => ({}));
}

/**
 * The session's model as the second reading calls it: it answers each
 * reading with the sentences given, and keeps each prompt that it read.
 *
 * @param on - Where the test hooks the engine's calls.
 * @param unshown - The sentences to answer with, or undefined to answer with
 *   no text.
 * @returns The prompts that the reader read.
 */
export function reader(
  on: On,
  unshown?: Array<{sentence: string; why: string}>,
): string[] {
  const prompts: string[] = [];
  on('session.model', () => ({value: 'claude-test'}));
  on('model.complete', (_, e) => {
    prompts.push(e.prompt);

    return {
      value: (unshown
        ? {
            isAnswered: true,
            text: JSON.stringify({unshown}),
            usage: {input_tokens: 1, output_tokens: 1},
            model: 'claude-test',
          }
        : {isAnswered: false, reason: 'empty-reply'}) as never,
    };
  });

  return prompts;
}

/**
 * The records' MCP server, answering each query with the rows given.
 *
 * @param on
 * @param rows
 * @param isError
 */
export function recordsServer(on: On, rows: number, isError = false) {
  on(
    'tool.call',
    {tool: QUERY_TOOL} as never,
    () =>
      ({
        result: JSON.stringify({
          jobComplete: true,
          totalRows: String(rows),
          rows: Array.from({length: rows}, (_, i) => ({f: [{v: `row ${i}`}]})),
        }),
        text: 'rows',
        ...(isError ? {isError: true} : {}),
      }) as never,
  );
}

/**
 * One query, as the agent calls the server's tool.
 *
 * @param $
 * @param sql
 */
export function query($: Engine, sql: string) {
  return $.tool.call({
    tool: QUERY_TOOL,
    query: sql,
  } as never);
}

export const READ_TOOL = 'mcp__tracker__issue_read';

/**
 * The tracker's MCP server, answering each read of the ticket with the
 * comments given, as JSON inside the result's text.
 *
 * @param on - Where the test hooks the engine's calls.
 * @param bodies - The comments' text.
 */
export function ticketServer(on: On, bodies: string[]) {
  on('tool.call', {tool: READ_TOOL} as never, () => ({
    result: JSON.stringify({
      content: [
        {
          type: 'text',
          text: JSON.stringify(bodies.map(body => ({body}))),
        },
      ],
    }),
    text: 'comments',
  }));
}

/**
 * The agent reading the ticket's comments.
 *
 * @param $ - The engine.
 */
export function readTicket($: Engine) {
  return $.tool.call({tool: READ_TOOL, issue: 1} as never);
}

export const COMMENT_TOOL = 'mcp__tracker__add_comment';

/**
 * The tracker's MCP server, taking each comment, or failing each one.
 *
 * @param on
 * @param isError
 */
export function trackerServer(on: On, isError = false) {
  on(
    'tool.call',
    {tool: COMMENT_TOOL} as never,
    () =>
      ({
        result: '{"id": 1}',
        text: 'posted',
        ...(isError ? {isError: true} : {}),
      }) as never,
  );
}

/**
 * The agent posting a comment on the ticket.
 *
 * @param $
 * @param body
 */
export function comment($: Engine, body: string) {
  return $.tool.call({
    tool: COMMENT_TOOL,
    ticket: 1,
    body,
  } as never);
}

/**
 * One of the mod's tools, as the agent calls it.
 *
 * @param $
 * @param name
 * @param input
 */
export function call($: Engine, name: string, input: object) {
  return $.tool.call({tool: `mcp__quollara__${name}`, ...input} as never);
}

/**
 * The incident opened, and the session started.
 *
 * @param $
 * @param input
 */
export async function opened($: Engine, input: object = OPENED) {
  await $.session.start({cwd: '/', surface: 'terminal', isInteractive: true});

  return call($, 'open_incident', input);
}

/**
 * The summary and the update in compose_update's result. The update is empty
 * when the result holds the summary alone.
 *
 * @param answer
 */
export function posted(answer: unknown): {
  note: string;
  summary: string;
  update: string;
} {
  const text = (answer as {result: string}).result;
  const [note = '', rest = ''] = text.split('\n----- summary -----\n');
  const [texts = ''] = rest.split('\n----- end -----');
  const [summary = '', update = ''] = texts.split('\n----- update -----\n');

  return {note, summary, update};
}

/**
 * Answers the mod's read of its stored incident with the one given, as a
 * session that opened it left it, so that a test can draw the pane without
 * the tools.
 */
export function stored(on: On, incident: Incident): void {
  on('state.get', ($, e, next) =>
    e.key === 'incident'
      ? {value: {value: {shape: 'incident-5', value: incident}, version: 1}}
      : next(e),
  );
}
