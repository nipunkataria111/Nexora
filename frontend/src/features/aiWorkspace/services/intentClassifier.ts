import { WORKFLOW_INTENTS, type IntentClassification, type WorkflowIntent } from "../types";

/**
 * Maps a natural-language request to the tasks it asks for. The rule-based implementation below
 * is a stand-in; an API-backed classifier replaces it by implementing this interface.
 */
export interface IntentClassifier {
  classify: (request: string) => Promise<IntentClassification>;
}

const ANALYSIS_VERBS =
  "(?:analy[sz]e|analy[sz]ing|analysis of|review|summari[sz]e|break ?down|assess|parse|understand)";
const PRD_TERMS = "(?:prd|product requirements?(?: document)?)";
const FSD_TERMS = "(?:fsd|functional spec(?:ification)?s?(?: document)?)";
// Up to four filler words, so "analyze the healthcare claims PRD" matches but a verb at the
// start of one clause does not claim a document named in an unrelated clause.
const WITHIN_FOUR_WORDS = "(?:\\W+\\w+){0,4}?\\W+";

function buildPattern(source: string): RegExp {
  return new RegExp(source, "i");
}

function buildDocumentAnalysisPattern(documentTerms: string): RegExp {
  return buildPattern(
    `\\b${ANALYSIS_VERBS}\\b${WITHIN_FOUR_WORDS}${documentTerms}\\b|\\b${documentTerms}\\b${WITHIN_FOUR_WORDS}(?:analysis|breakdown)\\b`,
  );
}

const REQUIREMENT_ISSUE_TERMS =
  "(?:missing|gaps?|ambigu\\w+|unclear|incomplete|conflict\\w*|clarif\\w+)";

/** Patterns that state the task outright. A match means high confidence. */
const EXPLICIT_PATTERNS: Record<WorkflowIntent, readonly RegExp[]> = {
  analyze_prd: [buildDocumentAnalysisPattern(PRD_TERMS)],
  analyze_fsd: [buildDocumentAnalysisPattern(FSD_TERMS)],
  analyze_requirements: [
    buildPattern(`\\b${REQUIREMENT_ISSUE_TERMS}\\b${WITHIN_FOUR_WORDS}requirements?\\b`),
    buildPattern(`\\brequirements?\\b${WITHIN_FOUR_WORDS}${REQUIREMENT_ISSUE_TERMS}\\b`),
    buildPattern(
      `\\b(?:analy[sz]e|review|validate|check)\\b(?:\\W+\\w+){0,2}?\\W+requirements?\\b`,
    ),
  ],
  create_user_stories: [buildPattern("\\buser stor(?:y|ies)\\b")],
  generate_test_cases: [buildPattern("\\btest (?:cases?|scenarios?|suites?|plans?)\\b")],
  generate_jira_backlog: [buildPattern("\\bjira\\b|\\bbacklog\\b|\\bepics?\\b")],
};

/** A bare mention of a document with no stated task is read as "analyze it", with lower confidence. */
const IMPLICIT_DOCUMENT_PATTERNS: ReadonlyArray<{ intent: WorkflowIntent; pattern: RegExp }> = [
  { intent: "analyze_prd", pattern: buildPattern(`\\b${PRD_TERMS}\\b`) },
  { intent: "analyze_fsd", pattern: buildPattern(`\\b${FSD_TERMS}\\b`) },
];

/** Analyzing a PRD or FSD already validates its requirements, so the gap check is redundant. */
const SUBSUMES_REQUIREMENT_ANALYSIS: readonly WorkflowIntent[] = ["analyze_prd", "analyze_fsd"];

export function classifyRequestByRules(request: string): IntentClassification {
  // Iterating WORKFLOW_INTENTS keeps results in the order combined workflows run their tasks.
  const explicitIntents = WORKFLOW_INTENTS.filter((intent) =>
    EXPLICIT_PATTERNS[intent].some((pattern) => pattern.test(request)),
  );

  if (explicitIntents.length > 0) {
    const intents = explicitIntents.some((intent) => SUBSUMES_REQUIREMENT_ANALYSIS.includes(intent))
      ? explicitIntents.filter((intent) => intent !== "analyze_requirements")
      : explicitIntents;
    return { intents, confidence: "high" };
  }

  const implicitIntents = IMPLICIT_DOCUMENT_PATTERNS.filter(({ pattern }) =>
    pattern.test(request),
  ).map(({ intent }) => intent);
  return implicitIntents.length > 0
    ? { intents: implicitIntents, confidence: "medium" }
    : { intents: [], confidence: null };
}

export const ruleBasedIntentClassifier: IntentClassifier = {
  classify: (request) => Promise.resolve(classifyRequestByRules(request)),
};
