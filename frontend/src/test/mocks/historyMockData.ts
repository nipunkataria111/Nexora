/** Seeded run history and journals, shaped like `WorkflowRunHistoryResponse` / `JournalResponse`. */

export const MOCK_HISTORY_WORKFLOW_ID = "workflow-prd-to-backlog";

export const MOCK_COMPLETED_RUN_ID = "11111111-aaaa-4aaa-8aaa-000000000001";
export const MOCK_FAILED_RUN_ID = "22222222-bbbb-4bbb-8bbb-000000000002";
export const MOCK_EMPTY_JOURNAL_RUN_ID = "33333333-cccc-4ccc-8ccc-000000000003";

export interface MockHistoryRun {
  id: string;
  workflowId: string;
  runBy: string;
  agent: string;
  status: string;
  currentStep: string;
  duration: string;
  createdAt: string;
  updatedAt: string;
}

export interface MockJournalEvent {
  sequence: number;
  type: string;
  timestamp: string;
  data: Record<string, string>;
}

export const MOCK_HISTORY_RUNS: readonly MockHistoryRun[] = [
  {
    id: MOCK_EMPTY_JOURNAL_RUN_ID,
    workflowId: MOCK_HISTORY_WORKFLOW_ID,
    runBy: "",
    agent: "",
    status: "Pending",
    currentStep: "",
    duration: "00:00:00",
    createdAt: "2026-11-03T08:00:00Z",
    updatedAt: "2026-11-03T08:00:00Z",
  },
  {
    id: MOCK_FAILED_RUN_ID,
    workflowId: MOCK_HISTORY_WORKFLOW_ID,
    // A user who is no longer a project member: the id is shown as is.
    runBy: "subject-left-the-project",
    agent: "PRD Analyst Agent",
    status: "Failed",
    currentStep: "analyze",
    duration: "00:00:03.5000000",
    createdAt: "2026-11-02T10:00:00Z",
    updatedAt: "2026-11-02T10:00:04Z",
  },
  {
    id: MOCK_COMPLETED_RUN_ID,
    workflowId: MOCK_HISTORY_WORKFLOW_ID,
    runBy: "subject-raj.patel",
    agent: "PRD Analyst Agent",
    status: "Completed",
    currentStep: "stories",
    duration: "00:01:48.0120000",
    createdAt: "2026-11-01T09:00:00Z",
    updatedAt: "2026-11-01T09:01:48Z",
  },
];

function event(
  sequence: number,
  type: string,
  time: string,
  data: Record<string, string> = {},
): MockJournalEvent {
  return { sequence, type, timestamp: `2026-11-01T${time}Z`, data };
}

const ANALYST = { agentId: "agent-prd-analyst", agentName: "PRD Analyst Agent" };
const WRITER = { agentId: "agent-ba", agentName: "Story Writer Agent" };

const ANALYSIS_STATE = { analysis: "Three epics: intake, review, payout." };
const STORIES_STATE = {
  ...ANALYSIS_STATE,
  stories: JSON.stringify([{ title: "As a claimant I can upload a claim" }]),
};

export const MOCK_HISTORY_JOURNALS: Record<string, readonly MockJournalEvent[]> = {
  [MOCK_COMPLETED_RUN_ID]: [
    event(1, "RunSubmitted", "09:00:00", {
      workflowId: MOCK_HISTORY_WORKFLOW_ID,
      instruction: [
        "Turn the claims PRD into a backlog.",
        "",
        "Attached documents:",
        "- PRD_Claims.pdf (document_id: doc-claims)",
      ].join("\n"),
    }),
    event(2, "RunStarted", "09:00:01"),
    event(3, "StepStarted", "09:00:02", { stepId: "analyze", type: "Agent", ...ANALYST }),
    event(4, "ToolCalled", "09:00:10", { toolId: "tool-read-document" }),
    event(5, "ToolCompleted", "09:00:12", { toolId: "tool-read-document", truncated: "False" }),
    event(6, "StepCompleted", "09:00:40", {
      stepId: "analyze",
      state: JSON.stringify(ANALYSIS_STATE),
      tokenUsage: JSON.stringify({ inputTokens: 1200, outputTokens: 300, totalTokens: 1500 }),
      input: JSON.stringify("Analyse the attached PRD."),
      output: JSON.stringify("Three epics: intake, review, payout."),
      tools: JSON.stringify([{ Id: "tool-read-document", Name: "Read document" }]),
      skills: JSON.stringify([{ Id: "skill-prd-analysis", Name: "PRD Analysis" }]),
      executionTimeTaken: JSON.stringify({ milliseconds: 20600, seconds: 20.6 }),
      modelVersion: "model-2026-10",
      ...ANALYST,
    }),
    event(7, "StepStarted", "09:00:41", { stepId: "stories", type: "Agent", ...WRITER }),
    event(8, "StepCompleted", "09:01:47", {
      stepId: "stories",
      state: JSON.stringify(STORIES_STATE),
      tokenUsage: JSON.stringify({ inputTokens: 2000, outputTokens: 500, totalTokens: 2500 }),
      ...WRITER,
    }),
    event(9, "ArtifactCreated", "09:01:47", {
      artifactId: "artifact-1",
      fileName: "backlog.csv",
      contentType: "text/csv",
    }),
    event(10, "RunCompleted", "09:01:48"),
  ],
  [MOCK_FAILED_RUN_ID]: [
    event(1, "RunSubmitted", "10:00:00", { workflowId: MOCK_HISTORY_WORKFLOW_ID }),
    event(2, "RunStarted", "10:00:01"),
    event(3, "StepStarted", "10:00:01", { stepId: "analyze", type: "Agent", ...ANALYST }),
    event(4, "StepFailed", "10:00:04", {
      stepId: "analyze",
      code: "model.rate_limited",
      message: "The model provider rejected the request.",
      ...ANALYST,
    }),
    event(5, "RunFailed", "10:00:04", { code: "model.rate_limited" }),
  ],
  [MOCK_EMPTY_JOURNAL_RUN_ID]: [],
};
