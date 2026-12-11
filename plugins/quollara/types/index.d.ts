/**
 * @fileoverview The mod's types: the incident, its findings and the incident
 * log. Claude Code reads the PluginState at the end to check the mod's state.
 */

/**
 * The stages that the agent tracks an incident in, in order. Investigate
 * covers the loop's detect, triage and diagnose; resolve and prevent are the
 * loop's own.
 */
export type Stage = 'investigate' | 'resolve' | 'prevent';

/**
 * The parts that hold a finding, in order. Investigate has two, posted as
 * each is known: what happened, then the cause.
 */
export type Part = 'happened' | 'cause' | 'resolve' | 'prevent';

/** How a result reads: its colour comes from this, its words from the result. */
export type Tone = 'good' | 'late' | 'bad';

/** A value: text, or an instant the pane writes in the incident's time zone. */
export type Value = string | {at: string} | {from: string; to: string};

/** One labeled fact: the label in one column, the value beside it. */
export interface Fact {
  label: string;
  value: Value;
  /**
   * A finding's fact: the numbers of the calls that it rests on, empty when
   * no call showed it. Other facts, such as the header's, cite nothing.
   */
  calls?: number[];
}

/** A table whose last column may hold a result drawn as a coloured word. */
export interface Table {
  title: string;
  columns: string[];
  rows: Array<{cells: Value[]; tone?: Tone}>;
  /** The numbers of the calls that the table rests on. */
  calls?: number[];
}

/** A message the agent wrote for someone else to send, such as the producer. */
export interface Draft {
  title: string;
  text: string;
}

/** Where an action item stands: waiting on the team, or decided. */
export type ActionState = 'open' | 'decided';

/**
 * An action item: something the team keeps for itself, such as telling the
 * producer, and where it stands.
 */
export interface ActionItem {
  /** The question or the task, such as "Tell the producer that the file was late?". */
  label: string;
  state: ActionState;
  /** Where it stands, in a sentence, such as "The data owner decides.". */
  note: string;
}

/**
 * Where a part stands, as the agent stated it. What happened and cause are
 * done or waiting. Resolve waits on the team's action, passes again, or is
 * resolved. Prevent is proposed, agreed or declined. Resolved, agreed and
 * declined rest on the team's answer.
 */
export type Status =
  | 'done'
  | 'waiting'
  | 'passing'
  | 'resolved'
  | 'proposed'
  | 'agreed'
  | 'declined';

/** The team's answer that a status rests on, quoted from the call that read it. */
export interface TeamAnswer {
  /** The answer, word for word. */
  quote: string;
  /** The numbers of the calls that read the answer. */
  calls: number[];
}

/** A question that no call answered, and who can answer it. */
export interface Unknown {
  question: string;
  whoCanAnswer: string;
}

/** A part as a ticket shows it: its headline and its status. */
export interface TicketPart {
  headline: string;
  status: Status;
  /** What the part waits on, when it waits. */
  waitingOn?: string;
  /** The team's answer that the status rests on, word for word. */
  answer?: string;
}

/** The trackers the mod writes ticket text for. */
export type Tracker = 'github';

/**
 * What a ticket holds, as far as the mod knows: each part that its updates
 * cover, with its headline and status, and the action items that it shows.
 */
export interface OnTicket {
  parts: Partial<Record<Part, TicketPart>>;
  actions: ActionItem[];
}

/** What one part found, as the agent wrote it. */
export interface Finding {
  /** What the part found, in a few words. */
  headline?: string;
  /** Two or three sentences for someone who reads nothing else. */
  summary?: string;
  /** Where the part stands. */
  status: Status;
  /** What the part waits on, when it waits. */
  waitingOn?: string;
  /** The team's answer that the status rests on. */
  answer?: TeamAnswer;
  /** What calls showed, each fact with the calls that showed it. */
  facts: Fact[];
  /** The questions that no call answered. */
  unknowns?: Unknown[];
  /** The agent's own reading or proposal, one labeled line each. */
  assessment?: Fact[];
  tables?: Table[];
  /** Messages for the team to send, kept in the ticket with the part. */
  drafts?: Draft[];
}

/** One incident, as the pane shows it. */
export interface Incident {
  /** The tracker the incident's ticket lives in, which its text is written for. */
  tracker: Tracker;
  title: string;
  /** The time zone the tracker shows the ticket's times in (IANA name). */
  timeZone: string;
  header: Fact[];
  /** What the ticket holds: given when the incident is taken up, kept as updates are seen posted. */
  ticket: OnTicket;
  /** The action items, each with where it stands. */
  actions: ActionItem[];
  findings: Partial<Record<Part, Finding>>;
  /** Each part's finding as its update was last seen posted, so an unchanged one is not posted twice. */
  posted: Partial<Record<Part, string>>;
  /** The update last composed, until a call that posts it is seen. */
  pending?: Pending;
}

/** A composed update, and what the ticket holds once it is posted. */
export interface Pending {
  /** Each part whose finding the update carries, as the ticket will show it, and the finding as JSON. */
  parts: Array<{part: Part; shown: TicketPart; finding: string}>;
  /** The action items as the update shows them. */
  actions: ActionItem[];
  /** The update's first line: a call whose input holds it posts the update. */
  marker: string;
}

/** Raw JSON, cut to what the pane shows; the full log keeps all of it. */
export interface Cut {
  text: string;
  /** How many characters were left out. */
  more: number;
}

/** One call the agent made, as the mod observed it: an MCP call, or a file read outside the plugin. */
export interface Call {
  /** The call's number in the incident log, from 1, in the order the calls started; the agent cites it. */
  number: number;
  id: string;
  tool: string;
  /** Instants, as ISO-8601 text. */
  started: string;
  ended: string;
  status: 'ok' | 'error' | 'refused';
  /** The parts whose findings name this call. */
  cited: Part[];
  /** The event as the hook received it. */
  event: Cut;
  /** The same event as the ticket's evidence shows it, cut far later. */
  arguments: Cut;
  /** The result as the call resolved. */
  result: Cut;
}

declare module 'claude-code' {
  interface PluginState {
    quollara: {
      /** The incident the agent opened, or none yet. */
      incident: Shaped<Incident | null>;
      /** Every call that the incident log keeps for this session, by number. */
      calls: Shaped<Call[]>;
      /** How many calls that the log keeps have started in this session. */
      started: Shaped<number>;
      /** The logs the reader opened, by key. */
      opened: Shaped<string[]>;
      /** The folder the full log is written to, once known. */
      logFolder: Shaped<string | null>;
    };
  }
}
