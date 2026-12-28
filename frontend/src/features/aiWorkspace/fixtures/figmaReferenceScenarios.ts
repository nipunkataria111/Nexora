/**
 * SIMULATED DEVELOPMENT FIXTURES: the four frames of the Figma mock-up (316:5, 316:1275,
 * 316:2545, 316:3844) as data, so the interface can be developed and compared against the design
 * without a backend that can produce those states.
 *
 * They are never production data: nothing outside `fixtures/` imports this file, the screen that
 * renders it only exists in development builds (`import.meta.env.DEV`), and it says so on screen.
 * Production components receive real run data through `useAiWorkspace`.
 */
import { NO_APPROVALS } from "../approvals/runApprovals";
import { NO_INPUT_REQUESTS } from "../humanInput/runInputRequests";
import type { RequirementsResult } from "../results/requirementsResult";
import type { RunStepStatus, RunView } from "../runView/runViewTypes";
import type { ThreadItem } from "../thread/threadTypes";

export const FIGMA_SCENARIO_NAMES = [
  "awaiting-input",
  "awaiting-input-with-search",
  "running",
  "completed",
] as const;
export type FigmaScenarioName = (typeof FIGMA_SCENARIO_NAMES)[number];

export interface FigmaScenario {
  /** The Figma frame this reproduces. */
  frameId: string;
  run: RunView;
  thread: ThreadItem[];
  /** The agent the composer is replying to; null for the normal message box. */
  replyTo: string | null;
  hasGlobalSearch: boolean;
  showPrototypeControls: boolean;
  projectName: string;
}

const PROJECT_NAME = "Healthcare Claims Platform";
const DOCUMENT_NAME = "Claims_PRD_v3.pdf";
const ASSISTANT = "NEXORA AI";
const BUSINESS_RULES_AGENT = "Business Rules Agent";

interface StepSeed {
  label: string;
  agentName: string;
  summary: string | null;
  durationMs: number | null;
}

const STEP_SEEDS: StepSeed[] = [
  {
    label: "Document Processing",
    agentName: "Document Processing Agent",
    summary: "Parsed 38 sections and 11 tables.",
    durationMs: 48_000,
  },
  {
    label: "PRD Analysis",
    agentName: "PRD Analysis Agent",
    summary: "Identified 42 requirements and 9 gaps.",
    durationMs: 112_000,
  },
  {
    label: "Business Rules",
    agentName: BUSINESS_RULES_AGENT,
    summary: "Extracted 14 business rules.",
    durationMs: 68_000,
  },
  {
    label: "Requirement Classification",
    agentName: "Requirement Classification Agent",
    summary: "Classified 42 requirements across 6 modules.",
    durationMs: 3000,
  },
  {
    label: "Requirement Validation",
    agentName: "Requirement Validation Agent",
    summary: "39 requirements validated, 3 flagged as gaps.",
    durationMs: 3000,
  },
  {
    label: "User Story Generation",
    agentName: "User Story Generation Agent",
    summary: "Generated 24 user stories.",
    durationMs: 3000,
  },
];

function buildRun(
  phase: RunView["phase"],
  statuses: readonly RunStepStatus[],
  overrides: Record<number, Partial<RunView["steps"][number]>> = {},
): RunView {
  const steps = STEP_SEEDS.map((seed, stepIndex) => ({
    id: `fixture-step-${stepIndex + 1}`,
    label: seed.label,
    agents: [{ id: `fixture-agent-${stepIndex + 1}`, name: seed.agentName, description: "" }],
    status: statuses[stepIndex],
    durationMs: statuses[stepIndex] === "completed" ? seed.durationMs : null,
    startedAtMs: null,
    summary: statuses[stepIndex] === "completed" ? seed.summary : null,
    ...overrides[stepIndex],
  }));
  return {
    runId: "7f3a21b4-0000-4000-8000-00000000fa11",
    displayId: "EX-7F3A21",
    workflowName: "PRD Analysis",
    phase,
    isCancelling: false,
    sourceDocuments: [DOCUMENT_NAME],
    stepsSource: "loaded",
    startedAtMs: null,
    endedAtMs: null,
    steps,
    completedCount: statuses.filter((status) => status === "completed").length,
    currentStep:
      steps.find((step) => step.status !== "queued" && step.status !== "completed") ?? null,
    approvals: NO_APPROVALS,
    inputs: NO_INPUT_REQUESTS,
  };
}

const USER_REQUEST: ThreadItem = {
  kind: "user",
  id: "fixture-user-request",
  text: "Analyze the attached PRD. List requirements, gaps and risks.",
  fileNames: [DOCUMENT_NAME],
};

const INTRO: ThreadItem = {
  kind: "agent",
  id: "fixture-intro",
  card: {
    label: ASSISTANT,
    paragraphs: [
      `Starting PRD Analysis on ${DOCUMENT_NAME}. Agents run one at a time, and I will ask you here if anything is missing.`,
    ],
  },
};

const EVENT_DOCUMENT_PROCESSING: ThreadItem = {
  kind: "event",
  id: "fixture-event-1",
  text: "Document Processing completed. Starting PRD Analysis Agent.",
};
const EVENT_PRD_ANALYSIS: ThreadItem = {
  kind: "event",
  id: "fixture-event-2",
  text: "PRD Analysis completed. Starting Business Rules Agent.",
};

const QUESTION_PARAGRAPHS = [
  "I need one clarification before I can continue analysing the business rules.",
  "How should the system handle duplicate claim submissions?",
];
const QUESTION_NOTE =
  "Missing from the PRD: The PRD does not explain how duplicate claim submissions should be handled.";
const ANSWER =
  "Flag duplicate claim submissions and send them for manual review before further processing.";
const INTERPRETATION =
  "Duplicate claim submissions will be flagged by the system and routed for manual review before any further processing.";

const AWAITING_INPUT_THREAD: ThreadItem[] = [
  USER_REQUEST,
  INTRO,
  EVENT_DOCUMENT_PROCESSING,
  EVENT_PRD_ANALYSIS,
  {
    kind: "input_request",
    id: "fixture-question",
    inputId: null,
    card: {
      label: BUSINESS_RULES_AGENT,
      needsInput: true,
      paragraphs: QUESTION_PARAGRAPHS,
      note: QUESTION_NOTE,
    },
    form: { initialAnswer: ANSWER },
  },
];

/** The conversation after the person answered, up to the agent's confirmation. */
const ANSWERED_THREAD: ThreadItem[] = [
  USER_REQUEST,
  INTRO,
  EVENT_DOCUMENT_PROCESSING,
  EVENT_PRD_ANALYSIS,
  {
    kind: "agent",
    id: "fixture-question-answered",
    card: {
      label: BUSINESS_RULES_AGENT,
      paragraphs: QUESTION_PARAGRAPHS,
      note: QUESTION_NOTE,
      footnote: "Answered and confirmed (version 1).",
    },
  },
  { kind: "user", id: "fixture-answer", text: ANSWER, fileNames: [] },
  {
    kind: "agent",
    id: "fixture-interpretation",
    card: {
      label: BUSINESS_RULES_AGENT,
      paragraphs: ["Here is how I understood your instruction:"],
      quote: INTERPRETATION,
      footnote: "Confirmed as version 1.",
    },
  },
  { kind: "user", id: "fixture-confirmation", text: `Confirmed: ${INTERPRETATION}`, fileNames: [] },
  {
    kind: "agent",
    id: "fixture-continuing",
    card: {
      label: BUSINESS_RULES_AGENT,
      paragraphs: ["Confirmation received. Continuing business rule analysis..."],
    },
  },
];

const REQUIREMENTS_RESULT: RequirementsResult = {
  title: "Requirements summary",
  summary: "5 requirements · 2 gaps flagged",
  requirements: [
    {
      id: "REQ-01",
      text: "Members submit claims electronically with attached supporting documents.",
      priority: "High",
      flags: [],
    },
    {
      id: "REQ-02",
      text: "Claims are validated against active eligibility within 5 seconds of submission.",
      priority: "High",
      flags: [],
    },
    {
      id: "REQ-03",
      text: "Adjudication rules are configurable by claim type without a release.",
      priority: "Medium",
      flags: [],
    },
    {
      id: "REQ-04",
      text: "Duplicate claims are detected and routed to manual review.",
      priority: "High",
      flags: ["Gap"],
    },
    {
      id: "REQ-05",
      text: "Payment status is visible to members in near real time.",
      priority: "Medium",
      flags: ["Gap"],
    },
  ],
};

const COMPLETED_THREAD: ThreadItem[] = [
  ...ANSWERED_THREAD,
  {
    kind: "agent",
    id: "fixture-business-rules-complete",
    card: {
      label: BUSINESS_RULES_AGENT,
      paragraphs: [
        "Business Rules analysis is complete. Requirement Classification Agent is now processing the confirmed requirements.",
      ],
    },
  },
  {
    kind: "event",
    id: "fixture-event-4",
    text: "Requirement Classification completed. Starting Requirement Validation Agent.",
  },
  {
    kind: "event",
    id: "fixture-event-5",
    text: "Requirement Validation completed. Starting User Story Generation Agent.",
  },
  {
    kind: "agent",
    id: "fixture-complete",
    card: { label: ASSISTANT, paragraphs: ["PRD Analysis is complete. All 6 agents finished."] },
  },
  { kind: "result", id: "fixture-result", result: REQUIREMENTS_RESULT },
];

const AWAITING_INPUT_RUN = buildRun(
  "needs_input",
  ["completed", "completed", "needs_input", "queued", "queued", "queued"],
  { 2: { durationMs: 47_000 } },
);

/** The run's card, as the conversation shows it: right under the first message. */
function withExecutionCard(run: RunView, thread: ThreadItem[]): ThreadItem[] {
  const card: ThreadItem = {
    kind: "execution",
    id: "fixture-execution",
    run,
    isActive: true,
    events: [],
    note: null,
    request: "",
    responses: [],
  };
  const firstMessage = thread.findIndex((item) => item.kind === "user");
  return [...thread.slice(0, firstMessage + 1), card, ...thread.slice(firstMessage + 1)];
}

const RUNNING_RUN = buildRun(
  "running",
  ["completed", "completed", "running", "queued", "queued", "queued"],
  { 2: { durationMs: 67_000, summary: "Analysing claim validation rules." } },
);

const COMPLETED_RUN = buildRun("completed", [
  "completed",
  "completed",
  "completed",
  "completed",
  "completed",
  "completed",
]);

export const FIGMA_SCENARIOS: Record<FigmaScenarioName, FigmaScenario> = {
  "awaiting-input": {
    frameId: "316:5",
    run: AWAITING_INPUT_RUN,
    thread: withExecutionCard(AWAITING_INPUT_RUN, AWAITING_INPUT_THREAD),
    replyTo: BUSINESS_RULES_AGENT,
    hasGlobalSearch: false,
    showPrototypeControls: true,
    projectName: PROJECT_NAME,
  },
  "awaiting-input-with-search": {
    frameId: "316:1275",
    run: AWAITING_INPUT_RUN,
    thread: withExecutionCard(AWAITING_INPUT_RUN, AWAITING_INPUT_THREAD),
    replyTo: BUSINESS_RULES_AGENT,
    hasGlobalSearch: true,
    showPrototypeControls: true,
    projectName: PROJECT_NAME,
  },
  running: {
    frameId: "316:2545",
    run: RUNNING_RUN,
    thread: withExecutionCard(RUNNING_RUN, [
      ...ANSWERED_THREAD,
      { kind: "working", id: "fixture-working", text: `${BUSINESS_RULES_AGENT} is working...` },
    ]),
    replyTo: null,
    hasGlobalSearch: true,
    showPrototypeControls: true,
    projectName: PROJECT_NAME,
  },
  completed: {
    frameId: "316:3844",
    run: COMPLETED_RUN,
    thread: withExecutionCard(COMPLETED_RUN, COMPLETED_THREAD),
    replyTo: null,
    hasGlobalSearch: true,
    showPrototypeControls: false,
    projectName: PROJECT_NAME,
  },
};

export function isFigmaScenarioName(value: string | null): value is FigmaScenarioName {
  return FIGMA_SCENARIO_NAMES.some((scenarioName) => scenarioName === value);
}
