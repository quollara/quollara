/**
 * @fileoverview Registers the mod's hooks with Claude Code.
 *
 * The agent drives the incident pane with four tools, one job each (tools/).
 * The mod watches the agent's other MCP calls, keeps each one in the incident
 * log, and tells the agent its number, so that a finding can cite the calls
 * it rests on. The /incident command opens the pane, which pane/draw.tsx
 * draws.
 *
 * This module alone reads and writes the mod's state: Claude Code lists the
 * values a mod keeps from the atoms that each file creates itself. The other
 * modules work on the values they are given.
 */

import {atom, read, update} from 'claude-code';
import type {EngineInterface, Register} from 'claude-code';

import type {Call, Incident, Step} from '../types';
import {
  evidenceOf,
  READING_SCHEMA,
  readingPrompt,
  readingNote,
  unshownIn,
} from './check';
import type {WholeCall} from './check';
import {shownStep, STEP_NAME, STEPS, TOOL_PREFIX} from './incident';
import {callOf, cite, hidden, hide, json, logFile, note} from './log';
import type {SeenCall} from './log';
import {drawPane} from './pane/draw';
import {
  COMPOSE_UPDATE,
  composeUpdate,
  TEXTS_START,
} from './tools/compose-update';
import {notePosted} from './tools/compose-update';
import type {ComposeUpdateInput} from './tools/compose-update';
import {OPEN_INCIDENT, openedText, openIncident} from './tools/open-incident';
import type {OpenIncidentInput} from './tools/open-incident';
import {
  citedCalls,
  RECORD_FINDING,
  recorded,
  recordFinding,
} from './tools/record-finding';
import type {RecordFindingInput} from './tools/record-finding';
import {
  UPDATE_ACTION_ITEMS,
  updated,
  updateActionItems,
} from './tools/update-action-items';
import type {UpdateActionItemsInput} from './tools/update-action-items';

const TOOLS = [
  OPEN_INCIDENT,
  RECORD_FINDING,
  UPDATE_ACTION_ITEMS,
  COMPOSE_UPDATE,
];

const PANE = 'incident';
const TITLE = 'Quollara incident';

// The dock's width asked for: Claude Code gives at most 45% of the terminal,
// so this asks for the most it gives. A width the person drags to wins.
const WIDEST = 400;

// Change a tag when its value's shape changes: it declines what an earlier
// version stored, which outlives a reload.

/** The incident that the agent opened, or null before it opens one. */
const liveIncident = atom(
  {plugin: 'quollara', key: 'incident'} as const,
  null as Incident | null,
  {shape: 'incident-5'},
);

/** Every call that the incident log keeps for this session, by number. */
const calls = atom({plugin: 'quollara', key: 'calls'} as const, [] as Call[], {
  shape: 'calls-3',
});

/**
 * How many MCP calls have started in this session. Each call takes its
 * number from it as it starts, so calls made side by side are numbered in the
 * order the agent made them, whichever ends first.
 */
const started = atom({plugin: 'quollara', key: 'started'} as const, 0, {
  shape: 'started-1',
});

/** The keys of the logs that the person opened in the pane. */
const opened = atom(
  {plugin: 'quollara', key: 'opened'} as const,
  [] as string[],
  {shape: 'opened-2'},
);

/** The folder that holds the full log, once the mod knows it. */
const logFolder = atom(
  {plugin: 'quollara', key: 'logFolder'} as const,
  null as string | null,
  {shape: 'log-folder-1'},
);

/**
 * Matches one of the mod's tools as the agent calls it.
 *
 * @param name - The tool's name, such as open_incident.
 * @returns A pattern that matches the tool's full name.
 */
function tool(name: string): RegExp {
  return new RegExp(`^${TOOL_PREFIX}${name}$`);
}

/**
 * Opens the incident pane.
 *
 * @param $ - The engine of the hook that opens the pane.
 */
async function showIncident($: EngineInterface): Promise<void> {
  await $.ui.open({id: PANE, title: TITLE, columns: WIDEST});
}

/**
 * Reads the texts that compose_update wrote beside the calls that the
 * findings cite, with the session's model and none of its history.
 *
 * @param $ - The engine of the hook that composed the texts.
 * @param composed - compose_update's result: how to post, then the texts.
 * @param log - The incident log's calls.
 * @returns The reading, as a note for the agent.
 */
async function secondReading(
  $: EngineInterface,
  composed: string,
  log: Call[],
): Promise<string> {
  const texts = composed
    .slice(Math.max(0, composed.indexOf(TEXTS_START)))
    .replace(/<details>[\s\S]*?<\/details>/g, '');
  try {
    const folder = await folderOf($);
    const evidence = await Promise.all(
      log
        .filter(call => call.cited.length > 0)
        .map(async call => evidenceOf(call, await wholeCall($, folder, call))),
    );
    const reply = await $.model.complete({
      model: await $.session.model(),
      prompt: readingPrompt([texts], evidence),
      schema: READING_SCHEMA,
    });

    return readingNote(reply.isAnswered ? unshownIn(reply.text) : undefined);
  } catch {
    return readingNote(undefined);
  }
}

/**
 * Reads a call as the full log keeps it, whole.
 *
 * @param $ - The engine of the hook that reads it.
 * @param folder - The folder of the session's full log.
 * @param call - The call's entry in the incident log.
 * @returns The call's event and result, or undefined when its file could not
 *   be read.
 */
async function wholeCall(
  $: EngineInterface,
  folder: string,
  call: Call,
): Promise<WholeCall | undefined> {
  try {
    const text = await $.fs.read(logFile(folder, call));

    return typeof text === 'string'
      ? (JSON.parse(text) as WholeCall)
      : undefined;
  } catch {
    return undefined;
  }
}

/**
 * Asks the agent to give each step a status before it ends its turn.
 *
 * @param steps - The steps that have no status.
 * @returns The note.
 */
function stopNote(steps: Step[]): string {
  const names = steps.map(one => STEP_NAME[one]).join(', ');

  return `Before you end, give each step of the incident a status. These have none: ${names}. Work each one whose evidence is at hand, or record it with record_finding as waiting, with what it waits on.`;
}

/** Registers the mod's hooks. Claude Code calls it when it loads the mod. */
export const register: Register = (on, options) => {
  // Text the person hides from the pane, such as an account name, before a
  // screenshot.
  const hiding = hidden(typeof options.hide === 'string' ? options.hide : '');

  on('session.start', async ($, e, next) => {
    await $.command.register({
      name: 'incident',
      description: 'Show the data incident pane',
    });
    for (const one of TOOLS) {
      await $.tool.register({...one, isDeferred: false});
    }

    return next(e);
  });

  on('command.run', {command: 'incident'}, async ($, e) => {
    if (e.args.trim()) {
      return {
        text: 'Use /incident with no arguments. It shows the incident pane.',
      };
    }
    await showIncident($);
    const incident = await read($, liveIncident);

    return {
      text: incident
        ? 'The incident pane shows the incident.'
        : 'No incident is open yet. The agent opens one with open_incident.',
    };
  });

  on('tool.run', {tool: tool(OPEN_INCIDENT.name)}, async ($, e) => {
    const applied = openIncident(
      await read($, liveIncident),
      e as unknown as OpenIncidentInput,
    );
    if ('error' in applied) {
      return {deny: applied.error};
    }
    await update($, liveIncident, () => applied.incident);
    await showIncident($);

    return {
      result: openedText(applied.incident),
    };
  }).catch(() => ({deny: 'The incident pane could not open the incident.'}));

  // A finding: put it in the incident, and name the calls it rests on.
  on('tool.run', {tool: tool(RECORD_FINDING.name)}, async ($, e) => {
    const input = e as unknown as RecordFindingInput;
    const applied = recordFinding(await read($, liveIncident), input);
    if ('error' in applied) {
      return {deny: applied.error};
    }
    const citing = cite(await read($, calls), input.step, citedCalls(input));
    if ('error' in citing) {
      return {deny: citing.error};
    }
    await update($, liveIncident, () => applied.incident);
    await update($, calls, list => {
      const named = cite(list, input.step, citedCalls(input));

      return 'calls' in named ? named.calls : list;
    });

    return {result: recorded(applied.incident, input.step)};
  }).catch(() => ({deny: 'The incident pane could not show this finding.'}));

  on('tool.run', {tool: tool(UPDATE_ACTION_ITEMS.name)}, async ($, e) => {
    const applied = updateActionItems(
      await read($, liveIncident),
      e as unknown as UpdateActionItemsInput,
    );
    if ('error' in applied) {
      return {deny: applied.error};
    }
    await update($, liveIncident, () => applied.incident);

    return {result: updated(applied.incident)};
  }).catch(() => ({
    deny: 'The incident pane could not show the action items.',
  }));

  // The ticket's text, written from the incident and the calls its findings
  // cite as they ran. A tool's result is text, as an MCP server's is.
  on('tool.run', {tool: tool(COMPOSE_UPDATE.name)}, async ($, e) => {
    const composed = composeUpdate(
      await read($, liveIncident),
      await read($, calls),
      e as unknown as ComposeUpdateInput,
    );
    if ('error' in composed) {
      return {deny: composed.error};
    }
    await update($, liveIncident, () => composed.incident);
    const reading = await secondReading($, composed.text, await read($, calls));

    return {result: `${reading}\n\n${composed.text}`};
  }).catch(() => ({deny: 'The update could not be composed.'}));

  // Before the agent ends its turn, each step has a status that the agent
  // gave it. The hook names the steps that have none, once a turn, and
  // judges nothing that the agent recorded.
  on('classic.Stop', async ($, e, next) => {
    const answer = await next(e);
    const incident = e.stop_hook_active ? null : await read($, liveIncident);
    const unstated = incident
      ? STEPS.filter(one => shownStep(incident, one) === undefined)
      : [];

    return unstated.length > 0
      ? {...answer, block: stopNote(unstated)}
      : answer;
  });

  // Every other MCP call, and every file that the agent reads outside the
  // plugin, such as a run record in a folder: run it unchanged, and keep it
  // in the incident log.
  on('tool.call', {tool: /^(mcp__.*|Read)$/}, async ($, e, next) => {
    if (
      (e.tool as string).startsWith(TOOL_PREFIX) ||
      (await isPluginFile($, e))
    ) {
      return next(e);
    }
    const number = await update($, started, count => count + 1).catch(
      () => undefined,
    );
    const at = new Date(await $.clock.now()).toISOString();
    const result = await next(e);
    const ended = new Date(await $.clock.now()).toISOString();
    const kept =
      number &&
      (await keepCall(
        $,
        {
          event: e,
          result,
          started: at,
          ended,
          workspace: (await $.process.hookEnv()).CLAUDE_PROJECT_DIR,
        },
        number,
      ));
    // The agent reads the call's number after the result, which reaches it
    // unchanged. The person never sees the note.
    if (kept && result.deny === undefined) {
      return {...result, context: [...(result.context ?? []), note(kept)]};
    }

    return result;
  }).catch(($, e, next) => next(e));

  on('ui.render', {component: 'Pane', requestId: PANE}, async ($, e) =>
    drawPane($.ui.resolve(e), e.props.bodyColumns, {
      incident: hide(await read($, liveIncident), hiding),
      calls: hide(await read($, calls), hiding),
      open: await read($, opened),
      folder: await read($, logFolder),
      toggle: key =>
        update($, opened, keys =>
          keys.includes(key) ? keys.filter(one => one !== key) : [...keys, key],
        ),
    }),
  );
};

/**
 * Keeps a call in the incident log, in the order of the calls' numbers, and
 * writes its full log file. When the call posts the pending update, the
 * incident counts the update as posted.
 *
 * Keeping the call is the mod's own business: a failure here never fails or
 * repeats the call.
 *
 * @param $ - The engine of the hook that saw the call.
 * @param seen - The call.
 * @param number - The call's number, taken when it started.
 * @returns The call's number in the log, or undefined when it could not be
 *   kept.
 */
async function keepCall(
  $: EngineInterface,
  seen: SeenCall,
  number: number,
): Promise<number | undefined> {
  try {
    const call = callOf(seen, number);
    await update($, calls, list =>
      [...list, call].sort((one, other) => one.number - other.number),
    );
    const posted = notePosted(
      await read($, liveIncident),
      seen.event,
      call.status,
    );
    if (posted) {
      await update($, liveIncident, () => posted);
    }
    await $.fs.write(
      logFile(await folderOf($), call),
      json({
        started: seen.started,
        ended: seen.ended,
        event: seen.event,
        result: seen.result,
      }),
    );

    return number;
  } catch {
    // The pane misses this call; the agent's work goes on.
    return undefined;
  }
}

/** A call as the hook receives it: the tool, and its input's fields. */
interface ToolEvent {
  tool: unknown;
  file_path?: unknown;
}

/**
 * Tells whether a call reads one of the plugin's own files, such as a skill's
 * guide. Those reads are not evidence, so the log leaves them out.
 *
 * @param $ - The engine of the hook that saw the call.
 * @param event - The call, as the hook received it.
 * @returns True when the call reads a file under the plugin's folder.
 */
async function isPluginFile(
  $: EngineInterface,
  event: ToolEvent,
): Promise<boolean> {
  if (event.tool !== 'Read' || typeof event.file_path !== 'string') {
    return false;
  }
  const root = (await $.process.hookEnv()).CLAUDE_PLUGIN_ROOT;

  return Boolean(root) && event.file_path.startsWith(`${root}/`);
}

/**
 * Gives the folder of the session's full log, and keeps it for later calls.
 *
 * @param $ - The engine of the hook that saw the call.
 * @returns The folder, under the plugin's data folder.
 */
async function folderOf($: EngineInterface): Promise<string> {
  const known = await read($, logFolder);
  if (known) {
    return known;
  }
  const env = await $.process.hookEnv();
  const folder = `${env.CLAUDE_PLUGIN_DATA}/logs/${env.CLAUDE_CODE_SESSION_ID}`;
  await update($, logFolder, () => folder);

  return folder;
}
