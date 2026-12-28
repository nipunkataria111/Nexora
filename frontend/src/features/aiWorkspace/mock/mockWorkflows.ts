// MOCK DATA — frontend prototype only. Workflow definitions, step results and output figures
// below are illustrative; no document is analysed and no agent runs. The backend replaces this
// catalog with real workflow definitions and agent assignments.
import type {
  ApprovalConfig,
  WorkflowDefinition,
  WorkflowStepDefinition,
  WorkspaceAgent,
} from "../types";
import { MOCK_AGENTS } from "./mockAgents";
import {
  AMBIGUOUS_REQUIREMENT_ITEMS,
  FSD_OUTPUTS,
  JIRA_BACKLOG_OUTPUTS,
  PRD_OUTPUTS,
  PRD_TO_BACKLOG_OUTPUTS,
  REQUIREMENTS_OUTPUTS,
  SPEC_CONFLICT_ITEMS,
  TEST_CASES_OUTPUTS,
  USER_STORIES_OUTPUTS,
} from "./mockOutputs";

const AGENTS_BY_ID = new Map<string, WorkspaceAgent>(
  Object.values(MOCK_AGENTS).map((agent) => [agent.id, agent]),
);

function defineStep(
  id: string,
  agent: WorkspaceAgent,
  name: string,
  description: string,
  simulatedDurationMs: number,
  resultPreview: string,
  approval?: ApprovalConfig,
): WorkflowStepDefinition {
  return {
    id,
    name,
    description,
    agentId: agent.id,
    simulatedDurationMs,
    resultPreview,
    ...(approval ? { approval } : {}),
  };
}

// Steps that need a person's sign-off. Only some workflows include one, so both paths exist, and
// each lists the decisions it offers. Their output previews are the same findings the final result shows.
const AMBIGUOUS_REQUIREMENTS_APPROVAL: ApprovalConfig = {
  reason:
    "Three requirements have ambiguous acceptance criteria. Confirm how to treat them before the run continues.",
  summary: "3 of 18 requirements could not be validated as written.",
  outputPreview: AMBIGUOUS_REQUIREMENT_ITEMS,
  decisions: ["approve", "request_changes"],
};

const SPEC_CONFLICT_APPROVAL: ApprovalConfig = {
  reason: "Two requirements in the FSD conflict with the PRD. Decide which source takes priority.",
  summary: "2 conflicts found between the FSD and the PRD.",
  outputPreview: SPEC_CONFLICT_ITEMS,
  decisions: ["approve", "request_changes", "reject"],
};

const JIRA_IMPORT_APPROVAL: ApprovalConfig = {
  reason: "These items will be formatted for Jira import. Review them before they are prepared.",
  summary: "4 epics and 23 issues are ready to be prepared for import.",
  outputPreview: [
    "Epic: Claim intake (6 issues)",
    "Epic: Eligibility and validation (7 issues)",
    "Epic: Adjudication (6 issues)",
    "Epic: Notifications and reporting (4 issues)",
  ],
  decisions: ["approve", "request_changes"],
};

/** Fills in `agents` from the steps' agent assignments. */
function defineWorkflow(definition: Omit<WorkflowDefinition, "agents">): WorkflowDefinition {
  const agents: WorkspaceAgent[] = [];
  for (const step of definition.steps) {
    const agent = AGENTS_BY_ID.get(step.agentId);
    if (agent && !agents.includes(agent)) agents.push(agent);
  }
  return { ...definition, agents };
}

const analyzePrd = defineWorkflow({
  id: "workflow-analyze-prd",
  name: "Analyze PRD",
  description:
    "Reads a product requirements document and breaks it down into a structured summary.",
  intents: ["analyze_prd"],
  steps: [
    defineStep(
      "analyze-prd.ingest",
      MOCK_AGENTS.documentIngestion,
      "Ingest document",
      "Load the PRD and split it into sections.",
      900,
      "Loaded 47 pages and 9 sections.",
    ),
    defineStep(
      "analyze-prd.extract",
      MOCK_AGENTS.requirementExtraction,
      "Extract requirements",
      "Identify functional requirements in each section.",
      1300,
      "Found 18 functional requirements.",
    ),
    defineStep(
      "analyze-prd.rules",
      MOCK_AGENTS.businessRules,
      "Analyze business rules",
      "Collect the rules the requirements rely on.",
      1100,
      "Found 7 business rules.",
    ),
    defineStep(
      "analyze-prd.dependencies",
      MOCK_AGENTS.dependencyAnalysis,
      "Analyze dependencies",
      "Map dependencies on systems, data and teams.",
      1000,
      "Mapped 5 dependencies and 4 user roles.",
    ),
    defineStep(
      "analyze-prd.validate",
      MOCK_AGENTS.requirementValidation,
      "Validate requirements",
      "Check requirements for gaps and ambiguity.",
      1200,
      "3 requirements need clarification.",
      AMBIGUOUS_REQUIREMENTS_APPROVAL,
    ),
    defineStep(
      "analyze-prd.summarize",
      MOCK_AGENTS.summaryGeneration,
      "Generate summary",
      "Compile the findings into a structured breakdown.",
      800,
      "Summary ready.",
    ),
  ],
  outputs: PRD_OUTPUTS,
});

const analyzeFsd = defineWorkflow({
  id: "workflow-analyze-fsd",
  name: "Analyze FSD",
  description: "Reads a functional specification and maps its modules, interfaces and rules.",
  intents: ["analyze_fsd"],
  steps: [
    defineStep(
      "analyze-fsd.ingest",
      MOCK_AGENTS.documentIngestion,
      "Ingest document",
      "Load the FSD and split it into sections.",
      900,
      "Loaded 62 pages and 12 sections.",
    ),
    defineStep(
      "analyze-fsd.parse",
      MOCK_AGENTS.specParsing,
      "Parse specification",
      "Break the FSD into modules, flows and rules.",
      1300,
      "Identified 8 modules and 21 flows.",
    ),
    defineStep(
      "analyze-fsd.interfaces",
      MOCK_AGENTS.interfaceMapping,
      "Map interfaces",
      "Catalogue interfaces and data contracts.",
      1100,
      "Mapped 11 interfaces.",
    ),
    defineStep(
      "analyze-fsd.validate",
      MOCK_AGENTS.requirementValidation,
      "Validate requirements",
      "Check the specification for gaps and conflicts.",
      1200,
      "2 requirements conflict with the PRD.",
      SPEC_CONFLICT_APPROVAL,
    ),
    defineStep(
      "analyze-fsd.summarize",
      MOCK_AGENTS.summaryGeneration,
      "Generate summary",
      "Compile the findings into a structured breakdown.",
      800,
      "Summary ready.",
    ),
  ],
  outputs: FSD_OUTPUTS,
});

const analyzeRequirements = defineWorkflow({
  id: "workflow-analyze-requirements",
  name: "Analyze Requirements",
  description: "Finds missing, ambiguous and conflicting requirements in the project documents.",
  intents: ["analyze_requirements"],
  steps: [
    defineStep(
      "analyze-requirements.extract",
      MOCK_AGENTS.requirementExtraction,
      "Extract requirements",
      "Collect requirements from the project documents.",
      1200,
      "Collected 47 requirements.",
    ),
    defineStep(
      "analyze-requirements.ambiguity",
      MOCK_AGENTS.ambiguityDetection,
      "Detect ambiguity",
      "Find vague wording and undefined terms.",
      1100,
      "Found 3 ambiguous acceptance criteria.",
    ),
    defineStep(
      "analyze-requirements.validate",
      MOCK_AGENTS.requirementValidation,
      "Validate requirements",
      "Check for gaps, duplicates and conflicts.",
      1200,
      "Found 4 gaps and 1 conflict.",
    ),
    defineStep(
      "analyze-requirements.summarize",
      MOCK_AGENTS.summaryGeneration,
      "Generate gap report",
      "Compile the issues with suggested clarifying questions.",
      800,
      "Gap report ready.",
    ),
  ],
  outputs: REQUIREMENTS_OUTPUTS,
});

const createUserStories = defineWorkflow({
  id: "workflow-create-user-stories",
  name: "Create User Stories",
  description: "Turns analysed requirements into user stories with acceptance criteria.",
  intents: ["create_user_stories"],
  steps: [
    defineStep(
      "create-user-stories.context",
      MOCK_AGENTS.contextAnalysis,
      "Analyze context",
      "Gather personas, goals and constraints.",
      900,
      "Identified 4 personas.",
    ),
    defineStep(
      "create-user-stories.stories",
      MOCK_AGENTS.userStoryGeneration,
      "Generate stories",
      "Draft a user story for each requirement.",
      1400,
      "Drafted 23 user stories.",
    ),
    defineStep(
      "create-user-stories.criteria",
      MOCK_AGENTS.acceptanceCriteria,
      "Write acceptance criteria",
      "Add testable acceptance criteria to each story.",
      1300,
      "Wrote 71 acceptance criteria.",
    ),
    defineStep(
      "create-user-stories.quality",
      MOCK_AGENTS.qualityValidation,
      "Validate quality",
      "Check stories against INVEST guidelines.",
      1000,
      "21 stories pass; 2 need splitting.",
    ),
  ],
  outputs: USER_STORIES_OUTPUTS,
});

const generateTestCases = defineWorkflow({
  id: "workflow-generate-test-cases",
  name: "Generate Test Cases",
  description: "Designs test scenarios and test cases that cover the requirements.",
  intents: ["generate_test_cases"],
  steps: [
    defineStep(
      "generate-test-cases.analysis",
      MOCK_AGENTS.requirementAnalysis,
      "Analyze requirements",
      "Identify the testable behaviour in each requirement.",
      1000,
      "Identified 64 testable behaviours.",
    ),
    defineStep(
      "generate-test-cases.scenarios",
      MOCK_AGENTS.testScenarioGeneration,
      "Generate scenarios",
      "Derive positive, negative and edge-case scenarios.",
      1300,
      "Derived 52 scenarios.",
    ),
    defineStep(
      "generate-test-cases.design",
      MOCK_AGENTS.testCaseDesign,
      "Design test cases",
      "Write steps and expected results for each scenario.",
      1400,
      "Designed 96 test cases.",
    ),
    defineStep(
      "generate-test-cases.coverage",
      MOCK_AGENTS.coverageValidation,
      "Validate coverage",
      "Confirm each requirement has at least one test.",
      900,
      "94% requirement coverage.",
    ),
  ],
  outputs: TEST_CASES_OUTPUTS,
});

const generateJiraBacklog = defineWorkflow({
  id: "workflow-generate-jira-backlog",
  name: "Generate Jira Backlog",
  description: "Organises stories into epics and prepares them for import into Jira.",
  intents: ["generate_jira_backlog"],
  steps: [
    defineStep(
      "generate-jira-backlog.structure",
      MOCK_AGENTS.backlogStructuring,
      "Structure backlog",
      "Group stories into epics and order by priority.",
      1100,
      "Grouped stories into 4 epics.",
    ),
    defineStep(
      "generate-jira-backlog.prepare",
      MOCK_AGENTS.jiraPreparation,
      "Prepare Jira items",
      "Format epics and stories for Jira import.",
      1200,
      "Prepared 4 epics and 23 issues.",
      JIRA_IMPORT_APPROVAL,
    ),
    defineStep(
      "generate-jira-backlog.review",
      MOCK_AGENTS.qualityValidation,
      "Validate backlog",
      "Check for missing fields and broken links.",
      900,
      "No blocking issues found.",
    ),
  ],
  outputs: JIRA_BACKLOG_OUTPUTS,
});

const prdToBacklog = defineWorkflow({
  id: "workflow-prd-to-backlog",
  name: "PRD to Backlog",
  description: "Analyses a PRD, writes user stories and prepares a Jira backlog in one run.",
  intents: ["analyze_prd", "create_user_stories", "generate_jira_backlog"],
  steps: [
    defineStep(
      "prd-to-backlog.ingest",
      MOCK_AGENTS.documentIngestion,
      "Ingest document",
      "Load the PRD and split it into sections.",
      900,
      "Loaded 47 pages and 9 sections.",
    ),
    defineStep(
      "prd-to-backlog.extract",
      MOCK_AGENTS.requirementExtraction,
      "Extract requirements",
      "Identify functional requirements in each section.",
      1300,
      "Found 18 functional requirements.",
    ),
    defineStep(
      "prd-to-backlog.stories",
      MOCK_AGENTS.userStoryGeneration,
      "Generate stories",
      "Draft a user story for each requirement.",
      1400,
      "Drafted 23 user stories.",
    ),
    defineStep(
      "prd-to-backlog.criteria",
      MOCK_AGENTS.acceptanceCriteria,
      "Write acceptance criteria",
      "Add testable acceptance criteria to each story.",
      1200,
      "Wrote 71 acceptance criteria.",
    ),
    defineStep(
      "prd-to-backlog.structure",
      MOCK_AGENTS.backlogStructuring,
      "Structure backlog",
      "Group stories into epics and order by priority.",
      1100,
      "Grouped stories into 4 epics.",
    ),
    defineStep(
      "prd-to-backlog.prepare",
      MOCK_AGENTS.jiraPreparation,
      "Prepare Jira items",
      "Format epics and stories for Jira import.",
      1000,
      "Prepared 4 epics and 23 issues.",
      JIRA_IMPORT_APPROVAL,
    ),
  ],
  outputs: PRD_TO_BACKLOG_OUTPUTS,
});

export const MOCK_WORKFLOWS: readonly WorkflowDefinition[] = [
  analyzePrd,
  analyzeFsd,
  analyzeRequirements,
  createUserStories,
  generateTestCases,
  generateJiraBacklog,
  prdToBacklog,
];
