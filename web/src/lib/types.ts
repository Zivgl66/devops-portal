export type Role = "user" | "contributor" | "admin";

export interface DevPersona {
  key: string;
  name: string;
  email: string;
  roles: string[];
  department: string;
}

/** GET /api/auth/config: public settings the SPA needs to sign in. */
export interface AuthConfig {
  mode: "dev" | "entra";
  tenant_id: string | null;
  client_id: string | null;
  api_scope: string | null;
  dev_personas: DevPersona[];
}

/** GET /api/me */
export interface Me {
  id: string;
  name: string;
  email: string | null;
  role: Role;
  team: string | null;
  permissions: {
    work_tickets: boolean;
    view_dashboard: boolean;
    administer: boolean;
  };
  features: { jira: boolean; email: "log" | "smtp" | "ses" };
}

export interface Ref {
  id: string;
  name: string;
}

export interface UserRef extends Ref {
  email: string | null;
}

// --- forms ------------------------------------------------------------------------------

export type FieldType =
  | "text"
  | "textarea"
  | "select"
  | "multiselect"
  | "number"
  | "date"
  | "checkbox"
  | "url";

export interface FieldOption {
  value: string;
  label: string;
}

export interface FieldDef {
  key: string;
  label: string;
  type: FieldType;
  required?: boolean;
  help?: string | null;
  placeholder?: string | null;
  options?: FieldOption[];
  show_if?: { field: string; equals: string | boolean } | null;
}

export type FieldValues = Record<string, unknown>;

export interface TicketType {
  id: string;
  key: string;
  name: string;
  description: string;
  icon: string;
  color: string;
  form_version: number;
  fields: FieldDef[];
}

// --- tickets ----------------------------------------------------------------------------

export type Status =
  | "new"
  | "triaged"
  | "in_progress"
  | "waiting_on_user"
  | "resolved"
  | "closed"
  | "rejected"
  | "duplicate";

export type Priority = "P1" | "P2" | "P3" | "P4";

export interface TicketTypeRef {
  id: string;
  key: string;
  name: string;
  icon: string;
  color: string;
}

export type ClockState = "ok" | "warning" | "breached" | "paused" | "met" | "missed" | "stopped";

export interface Clock {
  state: ClockState;
  due_at: string | null;
  warn_at: string | null;
}

export interface SlaBadge extends Clock {
  clock: "response" | "resolution";
}

export interface TicketSummary {
  id: string;
  key: string;
  number: number;
  title: string;
  status: Status;
  priority: Priority;
  type: TicketTypeRef;
  requester: UserRef;
  assignee: UserRef | null;
  team: Ref | null;
  service: Ref | null;
  created_at: string;
  updated_at: string;
  sla: SlaBadge | null;
}

export interface TicketPage {
  items: TicketSummary[];
  total: number;
  page: number;
  page_size: number;
}

export interface ActivityItem {
  kind: "comment" | "event";
  id: string;
  created_at: string;
  internal: boolean;
  actor: UserRef | null;
  body?: string | null;
  type?: string | null;
  data?: Record<string, unknown> | null;
}

export interface Attachment {
  id: string;
  filename: string;
  content_type: string;
  size: number;
  uploaded_by: UserRef | null;
  created_at: string;
}

export interface TicketDetail extends TicketSummary {
  description: string;
  fields: FieldValues;
  form: FieldDef[];
  form_version: number;
  resolution: { category: Ref | null; notes: string | null; root_cause: string | null } | null;
  duplicate_of: string | null;
  first_response_at: string | null;
  resolved_at: string | null;
  closed_at: string | null;
  watchers: UserRef[];
  attachments: Attachment[];
  activity: ActivityItem[];
  permissions: {
    transitions: Status[];
    is_team: boolean;
    is_requester: boolean;
    can_assign_anyone: boolean;
    can_take: boolean;
    can_release: boolean;
    can_manage_watchers: boolean;
    is_watching: boolean;
  };
  sla_detail: { response: Clock | null; resolution: Clock | null; paused: boolean };
  jira: {
    key: string;
    url: string;
    status: string | null;
    status_category: "new" | "indeterminate" | "done" | null;
    assignee: string | null;
    synced_at: string | null;
  } | null;
  jira_defaults: { project: string; issue_type: string } | null;
}

export interface NotificationItem {
  id: number;
  kind: string;
  title: string;
  body: string;
  ticket_key: string | null;
  created_at: string;
  read: boolean;
}

export interface NotificationList {
  items: NotificationItem[];
  unread: number;
}

export interface EmailPref {
  key: string;
  label: string;
  enabled: boolean;
}

export interface SlaPolicy {
  priority: Priority;
  response_minutes: number;
  resolution_minutes: number;
  updated_at: string;
  updated_by: UserRef | null;
}

export interface TicketCounts {
  mine_open: number;
  team_open: number;
  watching_open: number;
  assigned_open: number;
  unassigned_open: number;
}

export interface Service {
  id: string;
  name: string;
  description: string;
  owner_team: Ref | null;
}

export interface UserSearchResult {
  id: string;
  name: string;
  email: string | null;
  team: string | null;
  role: Role;
}

// --- admin ------------------------------------------------------------------------------

export interface UserRow {
  id: string;
  name: string;
  email: string | null;
  role: Role;
  team: Ref | null;
  team_locked: boolean;
  is_active: boolean;
  last_seen_at: string;
}

export interface UnsentEmail {
  id: number;
  to: string;
  subject: string;
  created_at: string;
  attempts: number;
  last_error: string | null;
  /** null when the portal has given up. */
  next_attempt_at: string | null;
}

export interface EmailStatus {
  backend: "log" | "smtp" | "ses";
  sender: string;
  unsent: number;
  items: UnsentEmail[];
}

export interface TeamRow {
  id: string;
  name: string;
  members: number;
}

export interface KubernetesInfra {
  connector: string;
  namespace: string;
  deployment: string;
  label_selector: string;
}

export interface ServiceAdmin extends Service {
  is_active: boolean;
  infra: Record<string, Record<string, string | string[]> | null | undefined>;
}

export interface CategoryAdmin {
  id: string;
  name: string;
  description: string;
  is_active: boolean;
  sort_order: number;
}

export interface TicketTypeAdmin {
  id: string;
  key: string;
  name: string;
  description: string;
  icon: string;
  color: string;
  is_active: boolean;
  sort_order: number;
  default_assignee: UserRef | null;
  jira_project_key: string | null;
  jira_issue_type: string | null;
  agent_auto_run: boolean;
  form_version: number;
  fields: FieldDef[];
  ticket_count: number;
  versions: { version: number; created_at: string; created_by: UserRef | null; field_count: number }[];
}
