import {describe, expect, test} from 'claude-code/testing';
import {PANE, engine, call, opened} from '../support/engine';

describe('update_action_items', () => {
  test('shows each action item in the pane with its state and note', async ($, on) => {
    engine(on);
    await opened($);

    const answer = await call($, 'update_action_items', {
      items: [
        {
          label: 'Tell the producer?',
          state: 'open',
          note: 'The data owner decides.',
        },
        {
          label: 'Hold the report?',
          state: 'decided',
          note: 'Yes, until 9:10 AM.',
        },
      ],
    });
    const ui = await $.ui.mount({...PANE, surface: 'terminal'});

    expect(answer).toMatchObject({
      result:
        'The incident pane shows 2 action items. A new or changed action item is news for the team. Post it with compose_update, with update true.',
    });
    for (const text of [
      'Tell the producer?',
      'Open',
      'The data owner decides.',
      'Hold the report?',
      'Decided',
      'Yes, until 9:10 AM.',
    ]) {
      expect(await ui.find({type: 'Text', text})).toBeDefined();
    }
    await ui.unmount();
  });
});
