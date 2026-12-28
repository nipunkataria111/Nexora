import { describe, expect, it } from "vitest";
import { classifyRequestByRules, ruleBasedIntentClassifier } from "./intentClassifier";

describe("classifyRequestByRules", () => {
  it.each([
    ["Analyze the PRD for Healthcare Claims Platform and give me a full breakdown.", "analyze_prd"],
    ["Please review the product requirements document", "analyze_prd"],
    ["Analyze the FSD and summarize its modules", "analyze_fsd"],
    ["Create user stories with acceptance criteria", "create_user_stories"],
    ["Generate test cases for the checkout flow", "generate_test_cases"],
    ["Generate a Jira backlog of epics", "generate_jira_backlog"],
    ["Identify missing requirements", "analyze_requirements"],
  ])("maps %j to %s with high confidence", (request, expectedIntent) => {
    expect(classifyRequestByRules(request)).toEqual({
      intents: [expectedIntent],
      confidence: "high",
    });
  });

  it("returns every task in a combined request, in execution order", () => {
    const classification = classifyRequestByRules(
      "Analyze the healthcare claims PRD, identify missing requirements, create user stories, and generate test cases.",
    );

    // "missing requirements" is covered by analysing the PRD, so it is not a separate task.
    expect(classification).toEqual({
      intents: ["analyze_prd", "create_user_stories", "generate_test_cases"],
      confidence: "high",
    });
  });

  it("orders tasks canonically regardless of how the request is phrased", () => {
    const classification = classifyRequestByRules(
      "Push everything to Jira, but first write test cases and user stories",
    );
    expect(classification.intents).toEqual([
      "create_user_stories",
      "generate_test_cases",
      "generate_jira_backlog",
    ]);
  });

  it("treats a document source as context, not as a request to analyze it", () => {
    expect(classifyRequestByRules("Create user stories from the PRD").intents).toEqual([
      "create_user_stories",
    ]);
  });

  it("reads a bare document mention as analysis with medium confidence", () => {
    expect(classifyRequestByRules("healthcare claims PRD")).toEqual({
      intents: ["analyze_prd"],
      confidence: "medium",
    });
  });

  it.each(["", "What is the weather like today?", "hello"])("matches nothing in %j", (request) => {
    expect(classifyRequestByRules(request)).toEqual({ intents: [], confidence: null });
  });

  it("is exposed through the asynchronous classifier interface", async () => {
    await expect(ruleBasedIntentClassifier.classify("Generate test cases")).resolves.toEqual({
      intents: ["generate_test_cases"],
      confidence: "high",
    });
  });
});
