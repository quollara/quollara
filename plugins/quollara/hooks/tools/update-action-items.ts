/**
 * @fileoverview The tool update_action_items. It keeps the action items: what
 * the team keeps for itself, such as telling the producer, and where each
 * stands. They change apart from the steps, because the team answers when it
 * answers.
 */

import type {ActionItem, Incident} from '../../types';
import {ACTIONS, NOT_OPEN} from '../incident';

/** The tool's name, description and input schema, as the agent reads them. */
export const UPDATE_ACTION_ITEMS = {
  name: 'update_action_items',
  title: 'Update action items',
  description: [
    'Replaces the action items in the incident pane.',
    'An action item is something the team keeps for itself, such as telling the producer.',
    'Give each item its state, open or decided, and a note that says where it stands.',
    'Give every item. An item that you leave out is removed.',
    'It changes only the pane. The next compose_update puts the changed items on the ticket.',
  ].join(' '),
  inputSchema: {
    type: 'object',
    properties: {
      items: {...ACTIONS, description: 'Every action item.'},
    },
    required: ['items'],
    additionalProperties: false,
  },
} as const;

/** The tool's input, as its schema allows it. */
export interface UpdateActionItemsInput {
  items: ActionItem[];
}

/**
 * Replaces the incident's action items.
 *
 * @param incident - The incident open in this session, or null.
 * @param input - The tool's input.
 * @returns The incident with its new action items, or an error for the agent.
 */
export function updateActionItems(
  incident: Incident | null,
  input: UpdateActionItemsInput,
): {incident: Incident} | {error: string} {
  if (!incident) {
    return {error: NOT_OPEN};
  }
  if (!Array.isArray(input.items)) {
    return {error: 'Give `items`, every action item.'};
  }

  return {incident: {...incident, actions: input.items}};
}

/**
 * Writes what the agent reads after the action items change.
 *
 * @param incident - The incident with its new action items.
 * @returns How many items the pane shows, and what to call to post them.
 */
export function updated(incident: Incident): string {
  const count = incident.actions.length;
  const shown =
    count === 0
      ? 'no action items'
      : `${count} action item${count === 1 ? '' : 's'}`;

  return `The incident pane shows ${shown}. A new or changed action item is news for the team: post it with compose_update, with update true.`;
}
