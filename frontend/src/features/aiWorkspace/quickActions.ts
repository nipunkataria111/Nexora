import type { QuickAction, WorkflowIntent } from "./types";

export const QUICK_ACTIONS: readonly QuickAction[] = [
  {
    id: "analyze-prd",
    label: "Analyze PRD",
    intent: "analyze_prd",
    promptTemplate: "Analyze the PRD for {project} and give me a full breakdown.",
  },
  {
    id: "analyze-fsd",
    label: "Analyze FSD",
    intent: "analyze_fsd",
    promptTemplate: "Analyze the FSD for {project} and summarize its modules and interfaces.",
  },
  {
    id: "create-user-stories",
    label: "Create User Stories",
    intent: "create_user_stories",
    promptTemplate: "Create user stories with acceptance criteria for {project}.",
  },
  {
    id: "generate-test-cases",
    label: "Generate Test Cases",
    intent: "generate_test_cases",
    promptTemplate: "Generate test cases that cover the requirements for {project}.",
  },
  {
    id: "generate-jira-backlog",
    label: "Generate Jira Backlog",
    intent: "generate_jira_backlog",
    promptTemplate: "Generate a Jira backlog of epics and stories for {project}.",
  },
  {
    id: "analyze-requirements",
    label: "Analyze Requirements",
    intent: "analyze_requirements",
    promptTemplate: "Identify missing or ambiguous requirements for {project}.",
  },
];

const FALLBACK_PROJECT_REFERENCE = "this project";

export function buildQuickActionPrompt(action: QuickAction, projectName: string | null): string {
  return action.promptTemplate.replace("{project}", projectName ?? FALLBACK_PROJECT_REFERENCE);
}

/** The quick action that represents a task; every intent has exactly one. */
export function findQuickActionForIntent(intent: WorkflowIntent): QuickAction {
  const quickAction = QUICK_ACTIONS.find((candidate) => candidate.intent === intent);
  if (!quickAction) throw new Error(`No quick action defined for intent: ${intent}`);
  return quickAction;
}
