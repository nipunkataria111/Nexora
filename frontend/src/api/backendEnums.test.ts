import { describe, expect, it } from "vitest";
import { readBackendEnum, toBackendEnum } from "./backendEnums";

const ROLES = ["product_owner", "qa_engineer", "developer"] as const;

describe("backend enum strings", () => {
  it.each(["ProductOwner", "product_owner", "Product Owner", "PRODUCT-OWNER"])(
    "reads %s as product_owner",
    (backendValue) => {
      expect(readBackendEnum(backendValue, ROLES)).toBe("product_owner");
    },
  );

  it("returns null for unknown, empty or non-string values", () => {
    expect(readBackendEnum("Architect", ROLES)).toBeNull();
    expect(readBackendEnum("  ", ROLES)).toBeNull();
    expect(readBackendEnum(3, ROLES)).toBeNull();
  });

  it("writes PascalCase", () => {
    expect(toBackendEnum("qa_engineer")).toBe("QaEngineer");
    expect(toBackendEnum("developer")).toBe("Developer");
    expect(toBackendEnum("at_risk")).toBe("AtRisk");
  });
});
