export const PROJECT_STATUSES = ["active", "inactive", "archived"] as const;
export type ProjectStatus = (typeof PROJECT_STATUSES)[number];

/** A project role a phase can be given: the people holding it see the workflows of the phase. */
export interface PhaseRole {
  id: string;
  name: string;
  description: string;
}

export interface PlanPhase {
  id: string;
  name: string;
  description: string;
  position: number;
  /** true: it depends on whichever phase is just before it; false: on its own list. */
  followsPrevious: boolean;
  /** Who sees the workflows of the phase (the phase itself is visible to every member). */
  roles: PhaseRole[];
  /** false: an older phase nobody has given roles yet; its workflows are open to everyone who may read them. */
  roleRestricted: boolean;
  /** Whether this person is let into the phase's workflows (holds one of its roles, or it has none); false: shown greyed out. */
  canAccess: boolean;
  /** The earlier phases it follows (shown only: a phase never decides whether a workflow may run). */
  dependsOn: string[];
  canDelete: boolean;
  rowVersion: number;
  /** The phase's workflows in order; only the ones this person may see. */
  workflows: PhaseWorkflow[];
  hiddenWorkflowCount: number;
}

export interface PhaseWorkflow {
  workflowId: string;
  name: string;
}

export interface PhasePlan {
  /** false for readers and for inactive or archived projects. */
  editable: boolean;
  phases: PlanPhase[];
}

export interface NewPhase {
  name: string;
  description: string;
  /** At least one: the roles that see the workflows of the phase. */
  roleIds: string[];
  /** 1-based; omitted: after the last one. */
  position?: number;
}

export interface PhaseChanges {
  name?: string;
  description?: string;
  /** Replaces the phase's roles; never empty. */
  roleIds?: string[];
  followsPrevious?: boolean;
  dependsOn?: string[];
}

/** A functional role's name, as defined on the backend (`GET /admin/roles`), e.g. "QA Engineer". */
export type FunctionalRole = string;

export const PROJECT_HEALTH_STATES = ["healthy", "at_risk", "off_track"] as const;
export type ProjectHealth = (typeof PROJECT_HEALTH_STATES)[number];

export const KNOWLEDGE_STATUSES = ["ready", "processing", "failed"] as const;
export type KnowledgeStatus = (typeof KNOWLEDGE_STATUSES)[number];

export const INTEGRATION_STATUSES = ["connected", "needs_attention", "disconnected"] as const;
export type IntegrationStatus = (typeof INTEGRATION_STATUSES)[number];

export interface NamedOption {
  id: string;
  name: string;
}

export interface ProjectSummary {
  id: string;
  name: string;
  tenantName: string;
  domainName: string;
  /** null when no project manager is assigned ("Unassigned"). */
  projectManagerName: string | null;
  /** null when the backend sends a status the UI doesn't know ("—"). */
  status: ProjectStatus | null;
  configVersion: string;
  /** Assigned workflow ids (`ProjectResponse.workflows`); names are resolved separately. */
  workflowIds: string[];
  workflowNames: string[];
  /** Member count per functional role name, e.g. { "Business Analyst": 1 }. */
  roleCounts: Record<FunctionalRole, number>;
}

export interface ProjectMember {
  /** The member's address, lower-cased: the key rows and drafts are matched by. */
  id: string;
  /** The backend's user id: what `/members/{userId}` is addressed by. */
  userId: string;
  name: string;
  email: string;
  role: FunctionalRole;
}

export interface ProjectWorkflow {
  id: string;
  name: string;
  description: string;
}

export interface ProjectKnowledgeItem {
  id: string;
  name: string;
  category: string;
  source: string;
  status: KnowledgeStatus;
}

export interface ProjectIntegration {
  id: string;
  name: string;
  category: string;
  host: string;
  status: IntegrationStatus;
}

export interface ProjectActivityEntry {
  id: string;
  title: string;
  actorName: string;
  occurredAt: string;
}

export interface ProjectDetail extends ProjectSummary {
  description: string;
  tenantId: string;
  domainId: string;
  projectManagerId: string | null;
  health: ProjectHealth | null;
  createdAt: string;
  startDate: string;
  lastActivityAt: string | null;
  members: ProjectMember[];
  /** Workflows assigned to the project (`ProjectResponse.workflows`). */
  workflows: ProjectWorkflow[];
  /** Every workflow in the project: the choices for Workflow assignment. */
  projectWorkflows: ProjectWorkflow[];
  availableAgentIds: string[];
  knowledgeItems: ProjectKnowledgeItem[];
  integrations: ProjectIntegration[];
  activity: ProjectActivityEntry[];
}

/** Choices the project forms offer, served by the backend so they stay in sync with it. */
export interface ProjectFormOptions {
  domains: NamedOption[];
  tenants: NamedOption[];
  knowledgeItems: ProjectKnowledgeItem[];
  integrations: ProjectIntegration[];
}

export interface MemberDraft {
  /** Stable client key for list rendering; members have no id until saved. */
  draftKey: string;
  email: string;
  role: FunctionalRole;
}

export interface CreateProjectFormValues {
  name: string;
  description: string;
  domainId: string;
  tenantId: string;
  /** Id of the chosen user ("" for none). Members are added later on the Configure page. */
  projectManagerId: string;
  status: Extract<ProjectStatus, "active" | "inactive">;
  /** The phases to start with, first to last; optional, and editable later. */
  phases: PhaseDraft[];
}

export interface PhaseDraft {
  /** Stable client key for list rendering; phases have no id until saved. */
  draftKey: string;
  name: string;
  description: string;
  roleIds: string[];
}

/** An approved user (`ApplicationUserResponse`), for the project manager picker. */
export interface ApplicationUser {
  subject: string;
  email: string;
  displayName: string;
}

/** Partial updates sent from the Configure page sections. */
export type ProjectUpdate =
  | { section: "details"; name: string; description: string }
  | { section: "domain"; domainId: string; projectManagerId: string | null }
  | { section: "members"; members: Array<{ email: string; role: FunctionalRole }> }
  | { section: "workflows"; workflowIds: string[] }
  | { section: "agents"; agentIds: string[] }
  | { section: "knowledge"; knowledgeItemIds: string[] }
  | { section: "integrations"; integrationIds: string[] }
  | { section: "status"; status: ProjectStatus };
