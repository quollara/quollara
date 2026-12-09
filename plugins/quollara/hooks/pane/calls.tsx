/**
 * @fileoverview Draws the MCP calls behind a finding. The calls stay folded
 * under a button until the person opens them. Each call shows what every call
 * has, labeled, then its event and result as raw JSON.
 */

import type {Call} from '../../types';
import {labeled} from './kit';
import type {Kit} from './kit';
import {LOG_LABEL_COLUMNS, STATUS} from './look';

/** Which logs the person opened, and where the full log is. */
export interface LogView {
  /** The keys of the logs that are open. */
  open: readonly string[];
  /** The folder of the full log, once the mod knows it. */
  folder: string | null;
  /** Opens a folded log, or folds an open one. */
  toggle: (key: string) => Promise<unknown>;
}

/**
 * Draws a list of calls, folded until the person opens it.
 *
 * @param kit - What the pane draws with.
 * @param view - Which logs are open.
 * @param key - The log's key, unique in the pane.
 * @param list - The calls.
 * @param title - A line above the button.
 * @returns The log, or null when the list is empty.
 */
export function callLog(
  kit: Kit,
  view: LogView,
  key: string,
  list: Call[],
  title?: string,
) {
  if (list.length === 0) {
    return null;
  }
  const {Box, Text, Button} = kit.ui;
  const isOpen = view.open.includes(key);
  const count = `${list.length} MCP call${list.length === 1 ? '' : 's'}`;

  return (
    <Box flexDirection="column" marginTop={1}>
      {title && <Text dimColor>{title}</Text>}
      <Button
        key={key}
        label={isOpen ? `Hide log (${count})` : `Show log (${count})`}
        onPress={() => view.toggle(key)}
      />
      {isOpen && list.map(call => entry(kit, call))}
      {isOpen && view.folder && (
        <Box marginTop={1}>
          {labeled(
            kit,
            'Full log',
            <Text>{view.folder}</Text>,
            LOG_LABEL_COLUMNS,
          )}
        </Box>
      )}
    </Box>
  );
}

/**
 * Draws one call: what every call has, labeled, then its raw parts.
 *
 * @param kit - What the pane draws with.
 * @param call - The call.
 * @returns The call's entry.
 */
function entry(kit: Kit, call: Call) {
  const {Box, Text} = kit.ui;
  // One label column for the whole entry.
  const line = (label: string, value: Parameters<typeof labeled>[2]) =>
    labeled(kit, label, value, LOG_LABEL_COLUMNS);

  return (
    <Box flexDirection="column" marginTop={1}>
      {line('Number', <Text>{call.number}</Text>)}
      {line('MCP call', <Text>{call.tool}</Text>)}
      {line('Time', <Text>{kit.clock.clock(call.started)}</Text>)}
      {line('Duration', <Text>{duration(call)}</Text>)}
      {line('Status', <Text color={STATUS[call.status]}>{call.status}</Text>)}
      {line('Event', raw(kit, call.event))}
      {line('Result', raw(kit, call.result))}
    </Box>
  );
}

/**
 * Draws raw JSON cut short, and how much the full log adds. The terminal and
 * the desktop app highlight it; other surfaces draw plain text.
 *
 * @param kit - What the pane draws with.
 * @param part - The call's event or result, as the log keeps it.
 * @returns The JSON.
 */
function raw(kit: Kit, part: Call['event']) {
  const {Box, Text} = kit.ui;
  const Code = 'Code' in kit.ui ? kit.ui.Code : undefined;

  return (
    <Box flexDirection="column">
      {Code ? (
        <Code source={part.text} language="json" />
      ) : (
        <Text>{part.text}</Text>
      )}
      {part.more > 0 && (
        <Text dimColor>
          … {part.more.toLocaleString('en-US')} more characters
        </Text>
      )}
    </Box>
  );
}

/**
 * Writes how long a call ran.
 *
 * @param call - The call.
 * @returns The duration in seconds, with one decimal.
 */
function duration(call: Call): string {
  const ms = new Date(call.ended).getTime() - new Date(call.started).getTime();

  return `${(Math.max(0, ms) / 1000).toFixed(1)} s`;
}
