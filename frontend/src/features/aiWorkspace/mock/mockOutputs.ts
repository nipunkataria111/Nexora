// MOCK DATA — frontend prototype only. These results are illustrative: no document is analysed,
// so every figure, requirement ID and deliverable below is invented. The backend replaces this
// with the real results of a run.
import type { WorkflowOutputSummary } from "../types";

/** Shared with the PRD workflow's approval step, which reviews the same findings. */
export const AMBIGUOUS_REQUIREMENT_ITEMS = [
  "REQ-007: “The system shall process claims promptly” has no measurable threshold.",
  "REQ-014: “Authorized users” is not tied to a defined role.",
  "REQ-022: Rejection handling does not say who is notified.",
];

/** Shared with the FSD workflow's approval step. */
export const SPEC_CONFLICT_ITEMS = [
  "FSD §4.2 allows partial claim approval; PRD REQ-011 requires all-or-nothing approval.",
  "FSD §7.1 retains records for 5 years; PRD REQ-030 requires 7 years.",
];

export const PRD_OUTPUTS: WorkflowOutputSummary = {
  title: "PRD Analysis Complete",
  summary:
    "The PRD describes a claims intake and adjudication platform. It contains 18 functional requirements, 7 business rules and 5 dependencies across 4 user roles. 3 requirements need clarification before delivery planning.",
  metrics: [
    { label: "Functional requirements", value: 18 },
    { label: "Business rules", value: 7 },
    { label: "Dependencies", value: 5 },
    { label: "User roles", value: 4 },
  ],
  attention: [
    {
      id: "prd-ambiguous-requirements",
      reviewLabel: "Review requirements",
      title: "3 requirements need clarification",
      count: 3,
      explanation:
        "Their acceptance criteria are ambiguous or missing, which can affect estimates and testing.",
      affectedItems: AMBIGUOUS_REQUIREMENT_ITEMS,
    },
  ],
  deliverables: [
    {
      id: "prd-requirements-summary",
      name: "Requirements summary",
      description: "18 functional requirements grouped by area",
      preview: [
        "Claim intake: 6 requirements",
        "Eligibility and validation: 5 requirements",
        "Adjudication: 4 requirements",
        "Notifications and reporting: 3 requirements",
      ],
    },
    {
      id: "prd-business-rules",
      name: "Business rules register",
      description: "7 rules the requirements depend on",
      preview: [
        "BR-01: Claims must be submitted within 90 days of the date of service.",
        "BR-02: A claim needs a valid member ID and an active policy.",
        "BR-03: Claims above the review threshold go to a senior adjuster.",
      ],
    },
    {
      id: "prd-dependency-map",
      name: "Dependency map",
      description: "5 dependencies on systems and teams",
      preview: [
        "Eligibility service (external system)",
        "Provider directory (internal team)",
        "Payments gateway (external system)",
        "Document storage (internal platform)",
        "Notification service (internal platform)",
      ],
    },
    {
      id: "prd-clarification-list",
      name: "Clarification list",
      description: "Questions to resolve with the product owner",
      preview: [
        "REQ-007: What is the maximum processing time for a claim?",
        "REQ-014: Which roles count as “authorized users”?",
        "REQ-022: Who is notified when a claim is rejected, and how?",
      ],
    },
  ],
  followUpIntents: ["create_user_stories", "analyze_requirements", "generate_jira_backlog"],
};

export const FSD_OUTPUTS: WorkflowOutputSummary = {
  title: "FSD Analysis Complete",
  summary:
    "The FSD defines 8 modules with 21 flows and 11 interfaces. 2 of its requirements conflict with the PRD and need a decision on which source takes priority.",
  metrics: [
    { label: "Modules", value: 8 },
    { label: "Flows", value: 21 },
    { label: "Interfaces", value: 11 },
    { label: "Open conflicts", value: 2 },
  ],
  attention: [
    {
      id: "fsd-prd-conflicts",
      reviewLabel: "Review conflicts",
      title: "2 requirements conflict with the PRD",
      count: 2,
      explanation:
        "The two documents disagree, so the build target is unclear until one is chosen.",
      affectedItems: SPEC_CONFLICT_ITEMS,
    },
  ],
  deliverables: [
    {
      id: "fsd-module-breakdown",
      name: "Module breakdown",
      description: "8 modules with their flows",
      preview: [
        "Claim intake: 3 flows",
        "Eligibility: 4 flows",
        "Adjudication: 6 flows",
        "Payments: 4 flows",
        "Notifications: 4 flows",
      ],
    },
    {
      id: "fsd-interface-catalogue",
      name: "Interface catalogue",
      description: "11 interfaces and data contracts",
      preview: [
        "Eligibility API (REST, outbound)",
        "Payments gateway (REST, outbound)",
        "Provider directory feed (batch, inbound)",
      ],
    },
    {
      id: "fsd-conflict-list",
      name: "Conflict list",
      description: "2 conflicts with the PRD",
      preview: SPEC_CONFLICT_ITEMS,
    },
  ],
  followUpIntents: ["create_user_stories", "generate_test_cases", "generate_jira_backlog"],
};

export const REQUIREMENTS_OUTPUTS: WorkflowOutputSummary = {
  title: "Requirements Review Complete",
  summary:
    "47 requirements were reviewed. 3 have ambiguous acceptance criteria, 4 are missing detail and 1 conflicts with another requirement.",
  metrics: [
    { label: "Requirements reviewed", value: 47 },
    { label: "Ambiguous", value: 3 },
    { label: "Gaps", value: 4 },
    { label: "Conflicts", value: 1 },
  ],
  attention: [
    {
      id: "requirements-ambiguous",
      reviewLabel: "Review requirements",
      title: "3 requirements are ambiguous",
      count: 3,
      explanation: "Their acceptance criteria cannot be tested as written.",
      affectedItems: AMBIGUOUS_REQUIREMENT_ITEMS,
    },
  ],
  deliverables: [
    {
      id: "requirements-gap-report",
      name: "Gap report",
      description: "Ambiguities, gaps and conflicts by requirement",
      preview: [
        "3 ambiguous acceptance criteria",
        "4 requirements missing detail",
        "1 conflict between requirements",
      ],
    },
    {
      id: "requirements-clarifying-questions",
      name: "Clarifying questions",
      description: "Questions to resolve with the product owner",
      preview: [
        "REQ-007: What is the maximum processing time for a claim?",
        "REQ-014: Which roles count as “authorized users”?",
        "REQ-022: Who is notified when a claim is rejected?",
      ],
    },
  ],
  followUpIntents: ["create_user_stories", "generate_test_cases"],
};

export const USER_STORIES_OUTPUTS: WorkflowOutputSummary = {
  title: "User Stories Created",
  summary:
    "23 user stories with 71 acceptance criteria were drafted for 4 personas. 2 stories are too large and should be split before planning.",
  metrics: [
    { label: "User stories", value: 23 },
    { label: "Acceptance criteria", value: 71 },
    { label: "Personas", value: 4 },
    { label: "Need splitting", value: 2 },
  ],
  attention: [
    {
      id: "stories-too-large",
      reviewLabel: "Review stories",
      title: "2 stories need splitting",
      count: 2,
      explanation: "They are too large to finish in one sprint.",
      affectedItems: [
        "US-09: Submit a claim with attachments (13 points)",
        "US-17: Adjudicate and notify the member (21 points)",
      ],
    },
  ],
  deliverables: [
    {
      id: "stories-set",
      name: "User story set",
      description: "23 stories in “As a… I want… so that…” form",
      preview: [
        "US-01: As a member, I want to submit a claim online so that I don't need to post paper forms.",
        "US-02: As an adjuster, I want to see a claim's eligibility result so that I can decide faster.",
      ],
    },
    {
      id: "stories-acceptance-criteria",
      name: "Acceptance criteria",
      description: "71 criteria in Given/When/Then form",
      preview: [
        "US-01: Given a signed-in member, when they submit a complete claim, then they receive a reference number.",
        "US-01: Given a missing required field, when they submit, then the field is highlighted with a message.",
      ],
    },
  ],
  followUpIntents: ["generate_test_cases", "generate_jira_backlog"],
};

export const TEST_CASES_OUTPUTS: WorkflowOutputSummary = {
  title: "Test Cases Generated",
  summary:
    "96 test cases across 52 scenarios cover 94% of the requirements. 3 requirements do not have test coverage yet.",
  metrics: [
    { label: "Test cases", value: 96 },
    { label: "Scenarios", value: 52 },
    { label: "Coverage %", value: 94 },
    { label: "Uncovered requirements", value: 3 },
  ],
  attention: [
    {
      id: "tests-uncovered",
      reviewLabel: "Review requirements",
      title: "3 requirements have no test coverage",
      count: 3,
      explanation: "No test case traces back to them yet.",
      affectedItems: [
        "REQ-012: Duplicate claim detection",
        "REQ-019: Partial payment handling",
        "REQ-026: Audit log export",
      ],
    },
  ],
  deliverables: [
    {
      id: "tests-suite",
      name: "Test case suite",
      description: "96 test cases by scenario",
      preview: [
        "TC-001: Submit a complete claim — expect a reference number",
        "TC-002: Submit with a missing member ID — expect a validation error",
        "TC-003: Submit after the 90-day limit — expect rejection with a reason",
      ],
    },
    {
      id: "tests-coverage-matrix",
      name: "Coverage matrix",
      description: "Requirements mapped to test cases",
      preview: [
        "47 requirements checked",
        "44 covered by at least one test",
        "3 not covered (REQ-012, REQ-019, REQ-026)",
      ],
    },
  ],
  followUpIntents: ["generate_jira_backlog"],
};

export const JIRA_BACKLOG_OUTPUTS: WorkflowOutputSummary = {
  title: "Jira Backlog Prepared",
  summary:
    "4 epics and 23 issues were prepared for Jira import. This run is simulated, so nothing was sent to Jira.",
  metrics: [
    { label: "Epics", value: 4 },
    { label: "Issues", value: 23 },
    { label: "Blocking issues", value: 0 },
  ],
  attention: [],
  deliverables: [
    {
      id: "jira-import-file",
      name: "Backlog import file",
      description: "4 epics and 23 issues in import format",
      preview: [
        "Epic: Claim intake (6 issues)",
        "Epic: Eligibility and validation (7 issues)",
        "Epic: Adjudication (6 issues)",
        "Epic: Notifications and reporting (4 issues)",
      ],
    },
  ],
  followUpIntents: [],
};

export const PRD_TO_BACKLOG_OUTPUTS: WorkflowOutputSummary = {
  title: "PRD to Backlog Complete",
  summary:
    "The PRD was analysed, turned into 23 user stories and prepared as 4 epics for Jira import. This run is simulated, so nothing was sent to Jira.",
  metrics: [
    { label: "Functional requirements", value: 18 },
    { label: "User stories", value: 23 },
    { label: "Epics", value: 4 },
    { label: "Issues", value: 23 },
  ],
  attention: [],
  deliverables: [
    {
      id: "backlog-requirements-summary",
      name: "Requirements summary",
      description: "18 functional requirements grouped by area",
      preview: [
        "Claim intake: 6 requirements",
        "Eligibility and validation: 5 requirements",
        "Adjudication: 4 requirements",
        "Notifications and reporting: 3 requirements",
      ],
    },
    {
      id: "backlog-user-stories",
      name: "User story set",
      description: "23 stories with acceptance criteria",
      preview: [
        "US-01: As a member, I want to submit a claim online so that I don't need to post paper forms.",
        "US-02: As an adjuster, I want to see a claim's eligibility result so that I can decide faster.",
      ],
    },
    {
      id: "backlog-import-file",
      name: "Backlog import file",
      description: "4 epics and 23 issues in import format",
      preview: [
        "Epic: Claim intake (6 issues)",
        "Epic: Eligibility and validation (7 issues)",
        "Epic: Adjudication (6 issues)",
        "Epic: Notifications and reporting (4 issues)",
      ],
    },
  ],
  followUpIntents: ["generate_test_cases"],
};
