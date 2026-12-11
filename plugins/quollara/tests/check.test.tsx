import {describe, expect, test} from 'claude-code/testing';
import {
  call,
  engine,
  opened,
  query,
  reader,
  recordsServer,
  STORY,
  happenedCiting,
} from './support/engine';

describe('the second reading', () => {
  test('lists the sentences that the cited calls do not show, before the texts', async ($, on) => {
    engine(on);
    recordsServer(on, 1);
    reader(on, [
      {
        sentence: 'The file never arrived.',
        why: 'Each result shows one moment; none shows the hours between.',
      },
    ]);
    await opened($);
    await query($, 'SELECT 1');

    await call($, 'record_finding', happenedCiting([1]));
    const answer = (await call($, 'compose_update', {
      story: STORY,
      update: true,
    })) as {result: string};

    expect(answer.result).toMatch(
      /^A second reading of the texts against the cited calls found sentences that the calls do not show:\n- "The file never arrived\." Each result shows one moment; none shows the hours between\.\nFor each one, record the finding again/,
    );
    // The texts still follow, ready to post once the agent has decided.
    expect(answer.result).toContain(
      '## What happened: one late file, no bad data',
    );
  });

  test('reads the texts beside each cited call, without the evidence block', async ($, on) => {
    engine(on);
    recordsServer(on, 1);
    const prompts = reader(on, []);
    await opened($);
    await query($, 'SELECT 1');
    await query($, 'SELECT 2');

    await call($, 'record_finding', happenedCiting([2]));
    const answer = (await call($, 'compose_update', {
      story: STORY,
      update: true,
    })) as {result: string};

    expect(prompts).toHaveLength(1);
    expect(prompts[0]).toContain(
      '## What happened: one late file, no bad data',
    );
    expect(prompts[0]).toContain('### Call 2: mcp__records__query, ok');
    expect(prompts[0]).toContain('SELECT 2');
    // A call that no finding cites is not evidence.
    expect(prompts[0]).not.toContain('### Call 1:');
    expect(prompts[0]).not.toContain('<details>');
    expect(answer.result).toMatch(
      /^A second reading of the texts against the cited calls found no sentence that the calls do not show\./,
    );
  });

  test('reads a long result whole, not the start that the pane shows', async ($, on) => {
    engine(on);
    recordsServer(on, 300);
    const prompts = reader(on, []);
    await opened($);
    await query($, 'SELECT 1');

    await call($, 'record_finding', happenedCiting([1]));
    await call($, 'compose_update', {story: STORY, update: true});

    expect(prompts[0]).toContain('row 299');
    expect(prompts[0]).not.toMatch(/\n… \d+ characters not shown/);
  });

  test('says how much of a very long result it leaves out', async ($, on) => {
    engine(on);
    recordsServer(on, 3000);
    const prompts = reader(on, []);
    await opened($);
    await query($, 'SELECT 1');

    await call($, 'record_finding', happenedCiting([1]));
    await call($, 'compose_update', {story: STORY, update: true});

    expect(prompts[0]).not.toContain('row 2999');
    expect(prompts[0]).toMatch(/\n… \d+ characters not shown/);
  });

  test('says when the reading could not run, and still gives the texts', async ($, on) => {
    engine(on);
    reader(on);
    await opened($);

    await call($, 'record_finding', {
      part: 'happened',
      status: 'done',
      headline: 'the alert names the delivery',
      summary: 'An alert opened the ticket.',
      facts: [],
    });
    const answer = (await call($, 'compose_update', {
      story: STORY,
      update: true,
    })) as {result: string};

    expect(answer.result).toMatch(
      /^The second reading of the texts against the cited calls could not run\./,
    );
    expect(answer.result).toContain(
      '## What happened: the alert names the delivery',
    );
  });
});
