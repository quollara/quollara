import {describe, expect, test} from 'claude-code/testing';
import {
  PANE,
  QUERY_TOOL,
  HAPPENED,
  happenedCiting,
  STORY,
  typed,
  engine,
  recordsServer,
  query,
  call,
  opened,
  stored,
} from './support/engine';
import {INCIDENT} from './support/incident';

describe('the /incident command', () => {
  test('refuses arguments with how to use the command', async ($, on) => {
    engine(on);
    await $.session.start({cwd: '/', surface: 'terminal', isInteractive: true});

    for (const args of ['example', 'example report']) {
      expect(await $.command.run(typed(args))).toMatchObject({
        text: 'Use /incident with no arguments. It shows the incident pane.',
      });
    }
  });
});

describe('the incident pane', () => {
  test('reads as a report of the incident, each stage and part with its status', async ($, on) => {
    engine(on);
    stored(on, INCIDENT);
    await $.session.start({cwd: '/', surface: 'terminal', isInteractive: true});
    const answer = await $.command.run(typed(''));

    expect(answer).toMatchObject({
      text: 'The incident pane shows the incident.',
    });
    for (const surface of [
      'terminal',
      'desktop',
      'vscode',
      'mobile',
    ] as const) {
      const ui = await $.ui.mount({...PANE, surface});

      expect((await ui.find({type: 'Text', text: /arrived late$/}))?.text).toBe(
        'Daily file for 1 January arrived late',
      );
      expect(await ui.find({type: 'Text', text: 'ACTION ITEMS'})).toBeDefined();
      expect(await ui.find({type: 'Text', text: /\{\{/})).toBeUndefined();
      // Times show in the tracker's zone, UTC here, with AM or PM.
      expect(
        await ui.find({
          type: 'Text',
          text: 'The producer wrote the file at 8:40 AM. It was due at 6:00 AM.',
        }),
      ).toBeDefined();
      expect(
        await ui.find({type: 'Text', text: '2 Jan 2000, 10:02 AM'}),
      ).toBeDefined();
      expect(
        await ui.find({type: 'Text', text: 'File not found'}),
      ).toBeDefined();
      // Each stage says where it stands, and a part that has not ended says
      // its status in words.
      expect(
        await ui.findAll({
          type: 'Text',
          text: "data passes again, awaiting the team's confirmation",
        }),
      ).toHaveLength(2);
      expect(
        await ui.findAll({type: 'Text', text: 'proposed, awaiting the team'}),
      ).toHaveLength(2);
      expect(
        await ui.find({type: 'Text', text: /would have told/i}),
      ).toBeDefined();
      await ui.unmount();
    }
  });

  test('shows the three stages in order, each with its status', async ($, on) => {
    engine(on);
    stored(on, INCIDENT);
    await $.session.start({cwd: '/', surface: 'terminal', isInteractive: true});
    const ui = await $.ui.mount({...PANE, surface: 'vscode'});

    const names = await ui.findAll({
      type: 'Text',
      text: /^(Investigate|Resolve|Prevent)$/,
    });
    expect(names.map(one => one.text)).toEqual([
      'Investigate',
      'Resolve',
      'Prevent',
    ]);
    expect(await ui.find({type: 'Text', text: 'done'})).toBeDefined();
    await ui.unmount();
  });

  test('shows the calls made so far before the incident is open', async ($, on) => {
    engine(on);
    recordsServer(on, 3);
    await $.session.start({cwd: '/', surface: 'terminal', isInteractive: true});

    expect(await $.command.run(typed(''))).toMatchObject({
      text: 'No incident is open yet. The agent opens one with open_incident.',
    });
    await query($, 'SELECT 1');
    const ui = await $.ui.mount({...PANE, surface: 'terminal'});

    expect(
      await ui.find({type: 'Text', text: 'No incident open yet'}),
    ).toBeDefined();
    expect(
      await ui.find({type: 'Button', text: 'Show log (1 call)'}),
    ).toBeDefined();
    await ui.unmount();
  });

  test(
    'never shows the text that the person hides',
    {options: {hide: 'acme-prod=example, A consumer'}},
    async ($, on) => {
      engine(on);
      recordsServer(on, 1);
      await opened($);

      await query($, 'SELECT * FROM `acme-prod.records.runs`');
      await call($, 'record_finding', happenedCiting([1]));
      const ui = await $.ui.mount({...PANE, surface: 'terminal'});
      await ui.press({key: 'log-happened'});

      expect(
        await ui.find({
          type: 'Code',
          text: /example\.records\.runs/,
        }),
      ).toBeDefined();
      expect(await ui.find({type: 'Code', text: /acme-prod/})).toBeUndefined();
      expect(
        await ui.find({type: 'Text', text: '•••• of the data'}),
      ).toBeDefined();
      await ui.unmount();
    },
  );
});

describe('the incident log', () => {
  test('gives each call to the agent unchanged, followed by its number', async ($, on) => {
    engine(on);
    recordsServer(on, 1);
    await $.session.start({cwd: '/', surface: 'terminal', isInteractive: true});

    await query($, 'SELECT 1');
    const second = await query($, 'SELECT 2');

    expect(second).toMatchObject({
      text: 'rows',
      context: [
        'Incident log: call 2. Give this number in the calls of each fact or table of record_finding that rests on this call.',
      ],
    });
  });

  test('numbers calls made side by side in the order they started', async ($, on) => {
    engine(on);
    let finish: () => void = () => undefined;
    const slow = new Promise<void>(resolve => {
      finish = resolve;
    });
    on(
      'tool.call',
      {tool: QUERY_TOOL} as never,
      (async (_: unknown, e: {query: string}) => {
        if (e.query === 'SELECT slow') {
          await slow;
        }

        return {result: '{}', text: 'rows'};
      }) as never,
    );
    await $.session.start({cwd: '/', surface: 'terminal', isInteractive: true});

    const first = query($, 'SELECT slow');
    const second = await query($, 'SELECT fast');
    finish();

    expect(second).toMatchObject({
      context: [expect.stringContaining('Incident log: call 2.')],
    });
    expect(await first).toMatchObject({
      context: [expect.stringContaining('Incident log: call 1.')],
    });
  });

  test("numbers a file read outside the plugin, and not the plugin's own files", async ($, on) => {
    engine(on);
    on(
      'tool.call',
      {tool: 'Read'} as never,
      (() => ({
        result: '{}',
        text: 'file',
      })) as never,
    );
    await $.session.start({cwd: '/', surface: 'terminal', isInteractive: true});

    const guide = await $.tool.call({
      tool: 'Read',
      file_path: '/plugins/quollara/skills/guide.md',
    } as never);
    const record = await $.tool.call({
      tool: 'Read',
      file_path: '/work/records/run-1.json',
    } as never);

    expect(guide).not.toHaveProperty('context');
    expect(record).toMatchObject({
      context: [expect.stringContaining('Incident log: call 1.')],
    });
  });

  test('shows the calls that no finding cites apart', async ($, on) => {
    engine(on);
    recordsServer(on, 1);
    await opened($);

    await query($, 'SELECT 1');
    await query($, 'SELECT 2');
    await call($, 'record_finding', HAPPENED);
    const ui = await $.ui.mount({...PANE, surface: 'terminal'});

    expect(await ui.find({type: 'Text', text: 'OTHER CALLS'})).toBeDefined();
    expect(
      await ui.find({type: 'Button', text: 'Show log (2 calls)'}),
    ).toBeDefined();
    await ui.unmount();

    await call($, 'record_finding', {
      part: 'cause',
      status: 'done',
      facts: [{label: 'Cause', value: 'Late file', calls: [2]}],
    });
    const after = await $.ui.mount({...PANE, surface: 'terminal'});

    await after.press({key: 'log-cause'});
    await after.press({key: 'log-other'});
    expect(
      await after.findAll({type: 'Button', text: 'Hide log (1 call)'}),
    ).toHaveLength(2);
    expect(await after.find({type: 'Code', text: /SELECT 2/})).toBeDefined();
    expect(await after.find({type: 'Code', text: /SELECT 1/})).toBeDefined();
    await after.unmount();
  });

  test('shows a failed call as an error, and cuts a long result', async ($, on) => {
    engine(on);
    recordsServer(on, 400, true);
    await opened($);

    const result = await query($, 'SELECT broken');
    await call($, 'record_finding', happenedCiting([1]));
    const ui = await $.ui.mount({...PANE, surface: 'terminal'});
    await ui.press({key: 'log-happened'});

    // The call's own result reaches the agent unchanged.
    expect(result).toMatchObject({isError: true, text: 'rows'});
    expect(await ui.find({type: 'Text', text: 'error'})).toBeDefined();
    expect(
      await ui.find({type: 'Text', text: /^… [\d,]+ more characters$/}),
    ).toBeDefined();
    await ui.unmount();
  });
});

describe('the tools', () => {
  test('need the incident open first', async ($, on) => {
    engine(on);
    await $.session.start({cwd: '/', surface: 'terminal', isInteractive: true});

    for (const [name, input] of [
      ['record_finding', HAPPENED],
      ['update_action_items', {items: []}],
      ['compose_update', {story: STORY, update: true}],
    ] as const) {
      expect(await call($, name, input)).toMatchObject({
        text: 'No incident is open. Open it with open_incident first.',
      });
    }
  });
});

describe('the end of a turn', () => {
  test('names the parts that have no status, once a turn', async ($, on) => {
    engine(on);
    await opened($);

    await call($, 'record_finding', HAPPENED);
    const first = await $.classic.Stop({stop_hook_active: false});
    const again = await $.classic.Stop({stop_hook_active: true});

    expect(first).toMatchObject({
      block:
        'Before you end, give each part of the incident a status. Cause and Resolve have none. Work each one whose evidence is at hand, or record with record_finding where it stands. That is waiting, with what it waits on, or for Resolve passing once a later run passed.',
    });
    expect(again).not.toHaveProperty('block');
  });

  test('lets the turn end when each part but Prevent has a status, or no incident is open', async ($, on) => {
    engine(on);
    await $.session.start({cwd: '/', surface: 'terminal', isInteractive: true});

    expect(await $.classic.Stop({stop_hook_active: false})).not.toHaveProperty(
      'block',
    );
    await opened($);
    await call($, 'record_finding', HAPPENED);
    await call($, 'record_finding', {...HAPPENED, part: 'cause'});
    await call($, 'record_finding', {
      ...HAPPENED,
      part: 'resolve',
      status: 'waiting',
      waitingOn: "the team's rerun of the delivery",
    });
    expect(await $.classic.Stop({stop_hook_active: false})).not.toHaveProperty(
      'block',
    );
  });
});
