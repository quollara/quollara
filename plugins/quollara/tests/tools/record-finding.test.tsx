import {describe, expect, test} from 'claude-code/testing';
import {
  PANE,
  QUERY_TOOL,
  HAPPENED,
  happenedCiting,
  engine,
  recordsServer,
  query,
  call,
  opened,
  posted,
  readTicket,
  STORY,
  ticketServer,
} from '../support/engine';

describe('record_finding', () => {
  test('shows the calls that the finding cites, raw, under its part', async ($, on) => {
    const written: string[] = [];
    engine(on, written);
    recordsServer(on, 2);
    await opened($);

    await query(
      $,
      "SELECT step FROM delivery_steps WHERE delivery_key = 'day=2000-01-01'",
    );
    const answer = await call($, 'record_finding', happenedCiting([1]));
    const ui = await $.ui.mount({...PANE, surface: 'terminal'});

    expect(answer).toMatchObject({
      result: expect.stringContaining(
        "Recorded in the incident pane under What happened. Keep the ticket's summary current with compose_update. The parts stand as you recorded them. What happened, done. Cause, not started.",
      ),
    });
    expect(
      await ui.find({type: 'Text', text: '2 Jan 2000, 10:02 AM'}),
    ).toBeDefined();
    expect(
      await ui.find({type: 'Text', text: '1 (the file for 1 January)'}),
    ).toBeDefined();
    expect(await ui.find({type: 'Text', text: 'OTHER CALLS'})).toBeUndefined();

    await ui.press({key: 'log-happened'});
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

    await ui.press({key: 'log-happened'});
    expect(await ui.find({type: 'Text', text: QUERY_TOOL})).toBeUndefined();
    await ui.unmount();
  });

  test('names its calls again in place of the old ones', async ($, on) => {
    engine(on);
    recordsServer(on, 1);
    await opened($);

    await query($, 'SELECT 1');
    await query($, 'SELECT 2');
    await call($, 'record_finding', happenedCiting([1, 2]));
    await call($, 'record_finding', {
      part: 'happened',
      status: 'done',
      facts: [{label: 'Deliveries hit', value: '1', calls: [2]}],
    });
    const ui = await $.ui.mount({...PANE, surface: 'terminal'});

    expect(
      await ui.find({
        type: 'Button',
        text: 'Show log (1 call)',
        key: 'log-happened',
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
    const answer = await call($, 'record_finding', happenedCiting([1, 7]));

    expect(answer).toMatchObject({
      text: 'No call 7 in the incident log. It has calls 1 to 1.',
    });
    // The finding was not recorded.
    const ui = await $.ui.mount({...PANE, surface: 'terminal'});
    expect(
      await ui.find({type: 'Text', text: HAPPENED.headline}),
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
      ...HAPPENED,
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
      ...HAPPENED,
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
      ...HAPPENED,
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

  test('refuses a part that waits without saying on what', async ($, on) => {
    engine(on);
    await opened($);

    const answer = await call($, 'record_finding', {
      ...HAPPENED,
      status: 'waiting',
    });

    expect(answer).toMatchObject({
      text: 'Give in waitingOn what the part waits on.',
    });
  });

  test('keeps each part at the status given, and reads the parts back', async ($, on) => {
    engine(on);
    await opened($);

    await call($, 'record_finding', {
      ...HAPPENED,
      part: 'resolve',
      status: 'waiting',
      waitingOn: "the team's rerun of the delivery",
    });
    const answer = await call($, 'record_finding', {
      ...HAPPENED,
      part: 'prevent',
      status: 'proposed',
    });
    const ui = await $.ui.mount({...PANE, surface: 'terminal'});

    // The agent's own record, read back word for word.
    expect(answer).toMatchObject({
      result:
        "Recorded in the incident pane under Prevent. Keep the ticket's summary current with compose_update. The parts stand as you recorded them. What happened, not started. Cause, not started. Resolve, waits on the team's rerun of the delivery. Prevent, proposed, awaiting the team.",
    });
    expect(
      await ui.find({
        type: 'Text',
        text: "waits on the team's rerun of the delivery",
      }),
    ).toBeDefined();
    await ui.unmount();
  });

  test('refuses a status that the part does not take', async ($, on) => {
    engine(on);
    await opened($);

    const answer = await call($, 'record_finding', {
      ...HAPPENED,
      part: 'cause',
      status: 'resolved',
    });

    expect(answer).toMatchObject({
      text: 'Give Cause the status done or waiting.',
    });
  });

  test("refuses a status that rests on the team without the team's answer", async ($, on) => {
    engine(on);
    await opened($);

    const answer = await call($, 'record_finding', {
      ...HAPPENED,
      part: 'resolve',
      status: 'resolved',
    });

    expect(answer).toMatchObject({
      text: "resolved rests on the team. Give in answer the team's answer, word for word, with the call that read it. Until the team answers, keep the status that the evidence shows.",
    });
  });

  test('refuses an answer that no cited call shows word for word', async ($, on) => {
    engine(on);
    ticketServer(on, ['The rerun is done; the data is fine now.']);
    await opened($);
    await readTicket($);

    const answer = await call($, 'record_finding', {
      ...HAPPENED,
      part: 'resolve',
      status: 'resolved',
      answer: {quote: 'The data is fixed.', calls: [1]},
    });

    expect(answer).toMatchObject({
      text: "No cited call shows the team's answer as you quoted it. Quote it word for word from the call that read it, such as the call that read the ticket's comments.",
    });
  });

  test("shows a status that rests on the team with the team's answer, quoted", async ($, on) => {
    engine(on);
    ticketServer(on, ['The rerun is done;\nthe data is fine now.']);
    await opened($);
    await readTicket($);

    const answer = await call($, 'record_finding', {
      ...HAPPENED,
      part: 'resolve',
      status: 'resolved',
      answer: {quote: 'The rerun is done; the data is fine now.', calls: [1]},
    });
    const {summary} = posted(
      await call($, 'compose_update', {story: STORY, update: false}),
    );

    expect(answer).toMatchObject({
      result: expect.stringContaining(
        'Resolve, resolved. The team said “The rerun is done; the data is fine now.”',
      ),
    });
    expect(summary).toContain(
      '- **Resolve:** resolved. The team said “The rerun is done; the data is fine now.”.',
    );
  });

  test('computes the time between two instants, and writes both', async ($, on) => {
    engine(on);
    recordsServer(on, 1);
    await opened($);
    await query($, 'SELECT 1');

    await call($, 'record_finding', {
      ...HAPPENED,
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
