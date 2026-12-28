import { describe, expect, it } from "vitest";
import { readSkillFrontMatter, setSkillFrontMatter } from "./skillMarkdown";

describe("SKILL.md front matter", () => {
  it("updates existing keys and keeps other keys and the body", () => {
    const content = "---\nname: Old\nlicense: MIT\n---\n# Body\nText";
    expect(setSkillFrontMatter(content, { name: "New", description: "Does\nthings" })).toBe(
      "---\nname: New\nlicense: MIT\ndescription: Does things\n---\n# Body\nText",
    );
  });

  it("adds a front-matter block when there is none", () => {
    expect(setSkillFrontMatter("# Body", { name: "Skill" })).toBe("---\nname: Skill\n---\n# Body");
  });

  it("reads a value, or empty when missing", () => {
    expect(readSkillFrontMatter("---\nname: PRD Analysis\n---\n", "name")).toBe("PRD Analysis");
    expect(readSkillFrontMatter("# No front matter", "name")).toBe("");
  });
});
