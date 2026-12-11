import {describe, expect, test} from 'claude-code/testing';
import {
  PANE,
  QUERY_TOOL,
  TRIAGE,
  triageCiting,
  engine,
  recordsServer,
  query,
  call,
  opened,
  posted,
  STORY,
} from '../support/engine';

describe('record_finding', () => {
  test('shows the calls that the finding cites, raw, under its step', async ($, on) => {
    const written: string[] = [];
    engine(on, written);
    recordsServer(on, 2);
    await opened($);

    await query(
      $,
      "SELECT step FROM delivery_steps WHERE delivery_key = 'day=2000-01-01'",
    );
    const answer = await call($, 'record_finding', triageCiting([1]));
    const ui = await $.ui.mount({...PANE, surface: 'terminal'});

    expect(answer).toMatchObject({
      result: expect.stringContaining(
        "Recorded in the incident pane under Triage. Keep the ticket's summary current with compose_update. As you recorded it: Detect not started. Triage done.",
      ),
    });
    expect(
      await ui.find({type: 'Text', text: '2 Jan 2000, 10:02 AM'}),
    ).toBeDefined();
    expect(
      await ui.find({type: 'Text', text: '1 (the file for 1 January)'}),
    ).toBeDefined();
    expect(await ui.find({type: 'Text', text: 'OTHER CALLS'})).toBeUndefined();

    await ui.press({key: 'log-triage'});
    expect(await ui.find({type: 'Text', text: QUERY_TOOL})).toBeDefined();
    expect(await ui.find({type: 'Text', text: 'ok'})).toBeDefined();
    expect(await ui.find({type: 'Text', text: '8:23 PM'})).toBeDefined();
    expect(await ui.find({type: 'Text', text: '0.5 s'})).toBeDefined();
    // The event as the hook received it: the agent's own arguments, unlabeled.
    expect(
      await ui.find({type: 'Code', text: /"query": "SELECT step FROM/}),
    ).toBeDefined();
    expect(
      await ui.find({
        type: 'Code',
        text: /"query": "SELECT step FROM delivery_steps/,
      }),
    ).toBeDefined();
    expect(
      await ui.find({type: 'Text', text: '/data/quollara/logs/session-1'}),
    ).toBeDefined();
    expect(written).toHaveLength(1);
    expect(written[0]).toMatch(/^\/data\/quollara\/logs\/session-1\/.+\.json$/);

    await ui.press({key: 'log-triage'});
    expect(await ui.find({type: 'Text', text: QUERY_TOOL})).toBeUndefined();
    await ui.unmount();
  });

  test('names its calls again in place of the old ones', async ($, on) => {
    engine(on);
    recordsServer(on, 1);
    await opened($);

    await query($, 'SELECT 1');
    await query($, 'SELECT 2');
    await call($, 'record_finding', triageCiting([1, 2]));
    await call($, 'record_finding', {
      step: 'triage',
      status: 'done',
      facts: [{label: 'Deliveries hit', value: '1', calls: [2]}],
    });
    const ui = await $.ui.mount({...PANE, surface: 'terminal'});

    expect(
      await ui.find({
        type: 'Button',
        text: 'Show log (1 call)',
        key: 'log-triage',
      }),
    ).toBeDefined();
    expect(
      await ui.find({
        type: 'Button',
        text: 'Show log (1 call)',
        key: 'log-other',
      }),
    ).toBeDefined();
    await ui.unmount();
  });

  test('refuses a call that the log does not have', async ($, on) => {
    engine(on);
    recordsServer(on, 1);
    await opened($);

    await query($, 'SELECT 1');
    const answer = await call($, 'record_finding', triageCiting([1, 7]));

    expect(answer).toMatchObject({
      text: 'No call 7 in the incident log; it has calls 1 to 1.',
    });
    // The finding was not recorded.
    const ui = await $.ui.mount({...PANE, surface: 'terminal'});
    expect(
      await ui.find({type: 'Text', text: TRIAGE.headline}),
    ).toBeUndefined();
    await ui.unmount();
  });

  test('shows beside each fact and table the calls that showed it', async ($, on) => {
    engine(on);
    recordsServer(on, 1);
    await opened($);

    await query($, 'SELECT 1');
    await query($, 'SELECT 2');
    await call($, 'record_finding', {
      ...TRIAGE,
      facts: [{label: 'Deliveries hit', value: '1', calls: [2, 1]}],
      tables: [
        {
          title: 'Runs of the delivery',
          columns: ['Run', 'Result'],
          rows: [{cells: ['First', 'Failed']}],
          calls: [2],
        },
      ],
    });
    const ui = await $.ui.mount({...PANE, surface: 'terminal'});

    expect(await ui.find({type: 'Text', text: 'calls 1 and 2'})).toBeDefined();
    expect(await ui.find({type: 'Text', text: 'call 2'})).toBeDefined();
    await ui.unmount();
  });

  test('refuses a fact that no call showed, and says where it belongs', async ($, on) => {
    engine(on);
    await opened($);

    const answer = await call($, 'record_finding', {
      ...TRIAGE,
      facts: [{label: 'Why it was late', value: 'Not known', calls: []}],
    });

    expect(answer).toMatchObject({
      text: 'Give the calls that showed "Why it was late". What no call showed is an unknown, or your own reading in assessment.',
    });
  });

  test('shows what is not known and the assessment apart from the facts', async ($, on) => {
    engine(on);
    await opened($);

    await call($, 'record_finding', {
      ...TRIAGE,
      unknowns: [
        {question: 'Why was the file late?', whoCanAnswer: 'the producer'},
      ],
      assessment: [{label: 'Assumption', value: 'The file was half written'}],
    });
    const ui = await $.ui.mount({...PANE, surface: 'terminal'});

    expect(
      await ui.find({
        type: 'Text',
        text: 'Why was the file late? The producer can answer.',
      }),
    ).toBeDefined();
    expect(
      await ui.find({type: 'Text', text: 'The file was half written'}),
    ).toBeDefined();
    expect(await ui.find({type: 'Text', text: /call/})).toBeUndefined();
    await ui.unmount();
  });

  test('refuses a step that waits without saying on what', async ($, on) => {
    engine(on);
    await opened($);

    const answer = await call($, 'record_finding', {
      ...TRIAGE,
      status: 'waiting',
    });

    expect(answer).toMatchObject({
      text: 'Give in waitingOn what the step waits on.',
    });
  });

  test('keeps each step at the status given, and reads the steps back', async ($, on) => {
    engine(on);
    await opened($);

    await call($, 'record_finding', {
      ...TRIAGE,
      step: 'resolve',
      status: 'waiting',
      waitingOn: 'a passing run of the delivery',
    });
    const answer = await call($, 'record_finding', {
      ...TRIAGE,
      step: 'prevent',
    });
    const ui = await $.ui.mount({...PANE, surface: 'terminal'});

    // The agent's own record, read back word for word.
    expect(answer).toMatchObject({
      result:
        "Recorded in the incident pane under Prevent. Keep the ticket's summary current with compose_update. As you recorded it: Detect not started. Triage not started. Diagnose not started. Resolve waits on a passing run of the delivery. Prevent done. Report not started.",
    });
    expect(
      await ui.find({type: 'Text', text: 'a passing run of the delivery'}),
    ).toBeDefined();
    await ui.unmount();
  });

  test('computes the time between two instants, and writes both', async ($, on) => {
    engine(on);
    recordsServer(on, 1);
    await opened($);
    await query($, 'SELECT 1');

    await call($, 'record_finding', {
      ...TRIAGE,
      facts: [
        {
          label: 'No run between',
          value: {from: '2000-01-01T08:40:00Z', to: '2000-01-03T06:00:00Z'},
          calls: [1],
        },
      ],
    });
    const {update} = posted(
      await call($, 'compose_update', {story: STORY, update: true}),
    );

    expect(update).toContain(
      '- **No run between:** 1 day 21 hours 20 minutes, from 1 Jan 2000, 8:40 AM to 3 Jan 2000, 6:00 AM (call 1)',
    );
  });
});
