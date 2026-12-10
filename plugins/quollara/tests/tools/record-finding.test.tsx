import {describe, expect, test} from 'claude-code/testing';
import {
  PANE,
  QUERY_TOOL,
  TRIAGE,
  typed,
  engine,
  recordsServer,
  query,
  call,
  opened,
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
    const answer = await call($, 'record_finding', {...TRIAGE, calls: [1]});
    const ui = await $.ui.mount({...PANE, surface: 'terminal'});

    expect(answer).toMatchObject({
      result:
        "Recorded in the incident pane under Triage. Keep the ticket's summary current with compose_update.",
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
    await call($, 'record_finding', {...TRIAGE, calls: [1, 2]});
    await call($, 'record_finding', {step: 'triage', facts: [], calls: [2]});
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
    const answer = await call($, 'record_finding', {...TRIAGE, calls: [1, 7]});

    expect(answer).toMatchObject({
      text: 'No call 7 in the incident log; it has calls 1 to 1.',
    });
    expect(await $.command.run(typed(''))).toMatchObject({
      text: 'The incident pane shows the incident at Detect.',
    });
  });

  test('corrects an earlier step and keeps the current step', async ($, on) => {
    engine(on);
    await opened($);

    await call($, 'record_finding', TRIAGE);
    await call($, 'record_finding', {
      step: 'diagnose',
      facts: [{label: 'Cause', value: 'Late file'}],
    });
    const answer = await call($, 'record_finding', {
      step: 'triage',
      facts: [{label: 'Deliveries hit', value: '2'}],
    });

    expect(answer).toMatchObject({
      result: expect.stringContaining(
        'This corrects Triage; the incident stays at Diagnose.',
      ),
    });
  });

  test('stays at a step that waits while a later step starts', async ($, on) => {
    engine(on);
    await opened($);

    await call($, 'record_finding', {
      step: 'resolve',
      headline: 'no run of the delivery has passed',
      facts: [],
      done: false,
    });
    const waiting = await call($, 'record_finding', {
      step: 'prevent',
      headline: 'an earlier alert would have helped',
      facts: [],
    });
    const ui = await $.ui.mount({...PANE, surface: 'terminal'});

    expect(waiting).toMatchObject({
      result: expect.stringContaining(
        'Resolve waits, so the incident stays at Resolve.',
      ),
    });
    // The later step's finding shows, though the incident is not there yet.
    expect(
      await ui.find({type: 'Text', text: /an earlier alert would have helped/}),
    ).toBeDefined();
    await ui.unmount();

    const done = await call($, 'record_finding', {
      step: 'resolve',
      headline: 'a later run passed',
      facts: [],
    });
    expect(done).toMatchObject({
      result:
        "Recorded in the incident pane under Resolve. This corrects Resolve; the incident stays at Prevent. Keep the ticket's summary current with compose_update.",
    });
  });
});
