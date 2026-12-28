// MOCK DATA — frontend prototype only. These agents are not running anywhere; the backend
// replaces this file's contents with the agents assigned to each workflow.
import type { WorkspaceAgent } from "../types";

export const MOCK_AGENTS = {
  documentIngestion: {
    id: "agent-document-ingestion",
    name: "Document Ingestion Agent",
    responsibility: "Reads project documents and prepares their content for analysis.",
  },
  requirementExtraction: {
    id: "agent-requirement-extraction",
    name: "Requirement Extraction Agent",
    responsibility: "Pulls functional and non-functional requirements out of source documents.",
  },
  businessRules: {
    id: "agent-business-rules-analysis",
    name: "Business Rules Analysis Agent",
    responsibility: "Identifies the business rules the requirements depend on.",
  },
  dependencyAnalysis: {
    id: "agent-dependency-analysis",
    name: "Dependency Analysis Agent",
    responsibility: "Maps dependencies between requirements, systems and teams.",
  },
  requirementValidation: {
    id: "agent-requirement-validation",
    name: "Requirement Validation Agent",
    responsibility: "Flags ambiguous, conflicting or incomplete requirements.",
  },
  summaryGeneration: {
    id: "agent-summary-generation",
    name: "Summary Generation Agent",
    responsibility: "Condenses the findings into a structured summary.",
  },
  specParsing: {
    id: "agent-functional-spec-parsing",
    name: "Functional Spec Parsing Agent",
    responsibility: "Breaks a functional specification into modules, flows and rules.",
  },
  interfaceMapping: {
    id: "agent-interface-mapping",
    name: "Interface Mapping Agent",
    responsibility: "Catalogues the interfaces and data contracts the specification defines.",
  },
  ambiguityDetection: {
    id: "agent-ambiguity-detection",
    name: "Ambiguity Detection Agent",
    responsibility: "Finds vague acceptance criteria and undefined terms.",
  },
  contextAnalysis: {
    id: "agent-context-analysis",
    name: "Context Analysis Agent",
    responsibility: "Gathers the personas, goals and constraints needed to write stories.",
  },
  userStoryGeneration: {
    id: "agent-user-story-generation",
    name: "User Story Generation Agent",
    responsibility: "Drafts user stories from the analysed requirements.",
  },
  acceptanceCriteria: {
    id: "agent-acceptance-criteria",
    name: "Acceptance Criteria Agent",
    responsibility: "Writes testable acceptance criteria for each story.",
  },
  qualityValidation: {
    id: "agent-quality-validation",
    name: "Quality Validation Agent",
    responsibility: "Checks stories against INVEST and team quality guidelines.",
  },
  requirementAnalysis: {
    id: "agent-requirement-analysis",
    name: "Requirement Analysis Agent",
    responsibility: "Identifies the testable behaviour in each requirement.",
  },
  testScenarioGeneration: {
    id: "agent-test-scenario-generation",
    name: "Test Scenario Generation Agent",
    responsibility: "Derives positive, negative and edge-case scenarios.",
  },
  testCaseDesign: {
    id: "agent-test-case-design",
    name: "Test Case Design Agent",
    responsibility: "Turns scenarios into detailed, repeatable test cases.",
  },
  coverageValidation: {
    id: "agent-coverage-validation",
    name: "Coverage Validation Agent",
    responsibility: "Verifies every requirement is covered by at least one test.",
  },
  backlogStructuring: {
    id: "agent-backlog-structuring",
    name: "Backlog Structuring Agent",
    responsibility: "Groups stories into epics and orders them by priority.",
  },
  jiraPreparation: {
    id: "agent-jira-preparation",
    name: "Jira Preparation Agent",
    responsibility: "Prepares backlog items in the format Jira imports.",
  },
} as const satisfies Record<string, WorkspaceAgent>;
