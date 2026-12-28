/**
 * Seed data for the projects mock API. Projects mirror the backend's `ProjectResponse`; members
 * (`ProjectMemberResponse`), domains and tenants (`ProjectOptionResponse`) are stored alongside.
 */

export interface MockProjectMember {
  subject: string;
  email: string;
  displayName: string;
  functionalRole: string;
  permissionRoles: string[];
  joinedAt: string;
}

/** Mirrors the backend's `ProjectResponse`, plus its members (served by `/members`). */
export interface MockProject {
  id: string;
  name: string;
  configVersion: string;
  description: string;
  phase: string | null;
  status: "Active" | "Inactive" | "Archived";
  health: string | null;
  createdAt: string;
  startDate: string | null;
  lastActivityAt: string;
  tenantId: string | null;
  domainId: string | null;
  projectManager: string | null;
  workflows: string[];
  availableAgents: string[];
  members: MockProjectMember[];
}

/** The project the mock agents, skills and workflows belong to (first in the list). */
export const MOCK_PRIMARY_PROJECT_ID = "project-healthcare-claims";

export const MOCK_DOMAINS = [
  { id: "7d1a0000-0000-4000-8000-000000000001", name: "Healthcare" },
  { id: "7d1a0000-0000-4000-8000-000000000002", name: "Banking" },
  { id: "7d1a0000-0000-4000-8000-000000000003", name: "Retail" },
];

export const MOCK_TENANTS = [
  { id: "7e2b0000-0000-4000-8000-000000000001", name: "Contoso Healthcare" },
  { id: "7e2b0000-0000-4000-8000-000000000002", name: "Contoso Finance" },
  { id: "7e2b0000-0000-4000-8000-000000000003", name: "Contoso Retail" },
];

const [HEALTHCARE, BANKING, RETAIL] = MOCK_DOMAINS.map((domain) => domain.id);
const [HEALTHCARE_TENANT, FINANCE_TENANT, RETAIL_TENANT] = MOCK_TENANTS.map((tenant) => tenant.id);

export function buildMockMember(
  email: string,
  displayName: string,
  functionalRole: string,
): MockProjectMember {
  return {
    subject: `subject-${email.split("@")[0]}`,
    email,
    displayName,
    functionalRole,
    permissionRoles: ["Project Member"],
    joinedAt: "2026-09-01T09:00:00Z",
  };
}

function seedProject(
  id: string,
  name: string,
  overrides: Partial<Omit<MockProject, "id" | "name">> = {},
): MockProject {
  return {
    id,
    name,
    configVersion: "1",
    description: "",
    phase: "Build",
    status: "Active",
    health: "Healthy",
    createdAt: "2026-08-01T09:00:00Z",
    startDate: "2026-08-15T00:00:00Z",
    lastActivityAt: "2026-10-12T16:30:00Z",
    tenantId: HEALTHCARE_TENANT,
    domainId: HEALTHCARE,
    projectManager: null,
    workflows: [],
    availableAgents: [],
    members: [],
    ...overrides,
  };
}

export function createSeedProjects(): MockProject[] {
  return [
    seedProject(MOCK_PRIMARY_PROJECT_ID, "Healthcare Claims Platform", {
      description: "Automates claim intake, adjudication and payout for regional payers.",
      projectManager: "sara.kim@example.com",
      workflows: ["workflow-prd-to-backlog", "workflow-test-design"],
      availableAgents: ["agent-prd-analyst", "agent-qa", "agent-ba"],
      members: [
        buildMockMember("sara.kim@example.com", "Sara Kim", "Project Manager"),
        buildMockMember("raj.patel@example.com", "Raj Patel", "Business Analyst"),
        buildMockMember("lena.ortiz@example.com", "Lena Ortiz", "QA Engineer"),
      ],
    }),
    seedProject("project-patient-portal", "Patient Portal Modernization", {
      phase: "Design",
      members: [buildMockMember("omar.haddad@example.com", "Omar Haddad", "Developer")],
    }),
    seedProject("project-provider-directory", "Provider Directory Sync", { status: "Inactive" }),
    seedProject("project-pharmacy-benefits", "Pharmacy Benefits Engine", { health: "AtRisk" }),
    seedProject("project-telehealth", "Telehealth Scheduling", { phase: "Discovery" }),
    seedProject("project-digital-banking", "Digital Banking Platform", {
      tenantId: FINANCE_TENANT,
      domainId: BANKING,
      projectManager: "david.chen@example.com",
      members: [buildMockMember("david.chen@example.com", "David Chen", "Product Owner")],
    }),
    seedProject("project-fraud-detection", "Fraud Detection Console", {
      tenantId: FINANCE_TENANT,
      domainId: BANKING,
    }),
    seedProject("project-wealth-advisor", "Wealth Advisor Workbench", {
      tenantId: FINANCE_TENANT,
      domainId: BANKING,
      status: "Archived",
    }),
    seedProject("project-retail-loyalty", "Retail Loyalty Hub", {
      tenantId: RETAIL_TENANT,
      domainId: RETAIL,
    }),
  ];
}
