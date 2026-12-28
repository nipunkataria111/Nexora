/**
 * Seed data for the Agents mock API. Agents mirror the backend's `AgentResponse`: they belong
 * to a project and reference skills and an LLM configuration by id.
 */
import { MOCK_LLM_IDS } from "./llmConfigurationsHandlers";
import { MOCK_PRIMARY_PROJECT_ID } from "./projectsMockData";
import { SKILL_SEEDS } from "./skillsMockData";

/** Mirrors the backend's `AgentResponse`. */
export interface MockAgent {
  id: string;
  name: string;
  description: string;
  status: string;
  scope: string;
  modelId: string;
  instructions: string;
  skills: string[];
  maxTokens: number;
  maxCost: number;
  maxTurns: number;
  maxToolCalls: number;
  projectId: string;
  llmId: string;
  /** Ids of the project tools the agent can call. */
  tools: string[];
}

interface AgentSeed {
  id: string;
  name: string;
  description: string;
  status?: string;
  instructions: string;
  llmId: string;
  modelId: string;
  skills: string[];
}

const AGENT_SEEDS: AgentSeed[] = [
  {
    id: "agent-prd-analyst",
    description: "Extracts requirements, gaps and risks from PRDs",
    name: "PRD Analyst Agent",
    instructions: "Extract requirements, gaps and risks from PRDs.",
    llmId: MOCK_LLM_IDS.azureEastUs,
    modelId: "gpt-4.1",
    skills: ["skill-prd-analysis", "skill-requirement-analysis"],
  },
  {
    id: "agent-qa",
    description: "Generates test cases and reviews defects",
    name: "QA Agent",
    instructions: "Generate test cases and review defects.",
    llmId: MOCK_LLM_IDS.anthropic,
    modelId: "claude-sonnet-5",
    skills: ["skill-requirement-analysis", "skill-defect-analysis", "skill-user-story-generation"],
  },
  {
    id: "agent-ba",
    description: "Analyzes PRD/FSD and drafts user stories",
    name: "BA Agent",
    instructions: "Analyze PRD/FSD and draft user stories.",
    llmId: MOCK_LLM_IDS.azureEastUs,
    modelId: "gpt-4.1",
    skills: ["skill-prd-analysis", "skill-fsd-analysis", "skill-user-story-generation"],
  },
  {
    id: "agent-po",
    description: "Prioritizes backlog and writes acceptance criteria",
    name: "PO Agent",
    instructions: "Prioritize the backlog and write acceptance criteria.",
    llmId: MOCK_LLM_IDS.azureEastUs,
    modelId: "gpt-4.1",
    skills: ["skill-user-story-generation"],
  },
  {
    id: "agent-developer",
    description: "Reviews code and produces technical docs",
    name: "Developer Agent",
    instructions: "Review code and produce technical docs.",
    llmId: MOCK_LLM_IDS.anthropic,
    modelId: "claude-sonnet-5",
    skills: ["skill-fsd-analysis", "skill-requirement-analysis"],
  },
  {
    id: "agent-pm",
    description: "Summarizes sprint health and delivery risk",
    status: "Draft",
    name: "PM Agent",
    instructions: "Summarize sprint health and delivery risk.",
    llmId: MOCK_LLM_IDS.azureEastUs,
    modelId: "gpt-4.1",
    skills: ["skill-requirement-analysis"],
  },
  {
    id: "agent-defect-triage",
    description: "Clusters and prioritizes incoming defects",
    status: "Paused",
    name: "Defect Triage Agent",
    instructions: "Cluster and prioritize incoming defects.",
    llmId: MOCK_LLM_IDS.azureEastUs,
    modelId: "gpt-4.1",
    skills: ["skill-defect-analysis"],
  },
];

/** `AgentResponse.skillNames`, parallel to `skills` (unknown ids fall back to the id). */
export function toSkillNames(skillIds: readonly string[]): string[] {
  return skillIds.map(
    (skillId) => SKILL_SEEDS.find((seed) => seed.id === skillId)?.name ?? skillId,
  );
}

export function createSeedAgents(): MockAgent[] {
  return AGENT_SEEDS.map((seed) => ({
    ...seed,
    status: seed.status ?? "Active",
    scope: "Project",
    maxTokens: 64_000,
    maxCost: 5,
    maxTurns: 20,
    maxToolCalls: 40,
    projectId: MOCK_PRIMARY_PROJECT_ID,
    tools: [],
  }));
}
