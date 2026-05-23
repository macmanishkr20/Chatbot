/**
 * Agent tab registry — surfaces the supervisor's routing targets in the UI.
 * "auto" is the default (no hint sent → backend auto-routes). Other keys are
 * sent as `preferred_agent` and treated by the supervisor as a STRONG prior
 * (it may still override when the query is clearly out of domain).
 */
export type AgentKey = 'auto' | 'rag' | 'lms' | 'expense' | 'scorecard';

export interface AgentInfo {
  key: AgentKey;
  label: string;
  icon: string;  // mat-icon name
}

export const AGENTS: readonly AgentInfo[] = [
  { key: 'auto',      label: 'Auto',      icon: 'auto_awesome' },
  { key: 'rag',       label: 'Knowledge', icon: 'menu_book'    },
  { key: 'lms',       label: 'LMS',       icon: 'school'       },
  { key: 'expense',   label: 'Expense',   icon: 'receipt_long' },
  { key: 'scorecard', label: 'Scorecard', icon: 'leaderboard'  },
];
