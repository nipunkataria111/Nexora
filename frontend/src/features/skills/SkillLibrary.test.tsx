import { screen, waitFor, within } from "@testing-library/react";
import { chooseOption } from "../../test/chooseOption";
import { describe, expect, it } from "vitest";
import { renderApp } from "../../test/renderApp";
import { server } from "../../test/server";

async function findSkillsTable() {
  const table = await screen.findByRole("table", { name: "Skills" });
  await within(table).findByText("PRD Analysis");
  return table;
}

function findRow(table: HTMLElement, skillName: string) {
  const row = within(table)
    .getAllByRole("row")
    .find((tableRow) => within(tableRow).queryByText(skillName));
  if (!row) throw new Error(`No row for ${skillName}`);
  return row;
}

describe("Skill Library list", () => {
  it("lists the library's skills, named from their SKILL.md, with their status", async () => {
    const requests: string[] = [];
    server.events.on("request:start", ({ request }) => {
      requests.push(`${request.method} ${new URL(request.url).pathname}`);
    });
    renderApp("/skill-library");
    const table = await findSkillsTable();

    // The Skill Library is global, not inside a project.
    expect(requests).toContain("GET /api/skills");
    expect(within(table).getAllByRole("row")).toHaveLength(9); // header + 8 skills
    const defectRow = findRow(table, "Defect Analysis");
    expect(within(defectRow).getByText(/Cluster defects by root cause/)).toBeInTheDocument();
    expect(within(defectRow).getByText("Draft")).toBeInTheDocument();
    expect(within(findRow(table, "PRD Analysis")).getByText("Active")).toBeInTheDocument();
    server.events.removeAllListeners();
  });

  it("activates and deactivates a skill through the status endpoint", async () => {
    const statusBodies: unknown[] = [];
    server.events.on("request:start", async ({ request }) => {
      if (request.method === "PUT" && request.url.endsWith("/status")) {
        statusBodies.push(await request.clone().json());
      }
    });
    const { user } = renderApp("/skill-library");
    const table = await findSkillsTable();

    await user.click(screen.getByRole("button", { name: "Activate Defect Analysis" }));
    expect(await screen.findByText("Defect Analysis is now active.")).toBeInTheDocument();
    expect(within(findRow(table, "Defect Analysis")).getByText("Active")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Deactivate PRD Analysis" }));
    expect(await screen.findByText("PRD Analysis is now inactive.")).toBeInTheDocument();
    expect(statusBodies).toEqual([{ status: "Active" }, { status: "Inactive" }]);
    server.events.removeAllListeners();
  });

  it("switches to the cards view", async () => {
    const { user, router } = renderApp("/skill-library");
    await findSkillsTable();

    await user.click(screen.getByRole("radio", { name: "Cards" }));
    const cards = await screen.findByRole("list", { name: "Skills" });
    expect(within(cards).getByText("PRD Analysis")).toBeInTheDocument();
    await waitFor(() => expect(router.state.location.search).toContain("view=cards"));
  });

  it("blocks deleting a skill agents use, and deletes an unused one", async () => {
    const { user } = renderApp("/skill-library");
    const table = await findSkillsTable();

    await user.click(screen.getByRole("button", { name: "Delete PRD Analysis" }));
    await user.click(
      within(await screen.findByRole("dialog", { name: "Delete skill?" })).getByRole("button", {
        name: "Delete",
      }),
    );
    expect(await screen.findByText(/is used by 2 agents/)).toBeInTheDocument();
    expect(within(table).getByText("PRD Analysis")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Delete Documentation Generation" }));
    await user.click(
      within(await screen.findByRole("dialog", { name: "Delete skill?" })).getByRole("button", {
        name: "Delete",
      }),
    );
    await waitFor(() =>
      expect(within(table).queryByText("Documentation Generation")).not.toBeInTheDocument(),
    );
  });

  it("duplicates a skill from its SKILL.md", async () => {
    const { user } = renderApp("/skill-library");
    const table = await findSkillsTable();

    await user.click(screen.getByRole("button", { name: "Duplicate PRD Analysis" }));
    expect(await within(table).findByText("PRD Analysis (copy)")).toBeInTheDocument();
  });

  it("creates a skill manually with a starter SKILL.md and opens it in the editor", async () => {
    const captured: { createdSkill: FormData | null } = { createdSkill: null };
    server.events.on("request:start", async ({ request }) => {
      if (request.method === "POST" && request.url.endsWith("/skills")) {
        captured.createdSkill = await request.clone().formData();
      }
    });
    const { user, router } = renderApp("/skill-library");
    await findSkillsTable();

    await user.click(screen.getByRole("button", { name: "Add Skill" }));
    const dialog = await screen.findByRole("dialog", { name: "Add Skill" });
    await user.type(within(dialog).getByRole("textbox", { name: /Skill Name/ }), "Risk Scoring");
    await user.type(
      within(dialog).getByRole("textbox", { name: /Description/ }),
      "Score delivery risk per epic.",
    );
    await user.click(within(dialog).getByRole("radio", { name: /Create manually/ }));
    await user.click(within(dialog).getByRole("button", { name: /Continue/ }));

    expect(
      await screen.findByRole("heading", { level: 1, name: "Risk Scoring" }),
    ).toBeInTheDocument();
    // The backend assigns the id (the create response has no body, so the list is re-read).
    expect(router.state.location.pathname).toBe("/skill-library/skill-risk-scoring/edit");
    const createdSkill = captured.createdSkill;
    expect(createdSkill?.has("Id")).toBe(false);
    expect(createdSkill?.get("Version")).toBe("0.1.0");
    expect(createdSkill?.get("Status")).toBe("Draft");
    expect(createdSkill?.get("Provenance")).toBe("manual");
    expect(createdSkill?.get("Description")).toBe("Score delivery risk per epic.");
    // Multipart sends text fields with CRLF line endings.
    expect(String(createdSkill?.get("Body")).replace(/\r\n/g, "\n")).toContain(
      "name: Risk Scoring\ndescription: Score delivery risk per epic.",
    );
    server.events.removeAllListeners();
  });
});

describe("Skill detail", () => {
  it("shows the overview with the SKILL.md beneath it, and runs a test", async () => {
    const { user } = renderApp("/skill-library/skill-prd-analysis");

    expect(
      await screen.findByRole("heading", { level: 1, name: "PRD Analysis" }),
    ).toBeInTheDocument();
    const overview = screen.getByRole("region", { name: "Overview" });
    expect(
      within(overview)
        .getAllByRole("term")
        .map((term) => term.textContent),
    ).toEqual(["Category", "Status", "Last updated"]);
    expect(within(overview).getByText("Analysis")).toBeInTheDocument();
    expect(within(overview).getByText("Active")).toBeInTheDocument();
    expect(within(overview).queryByText("—")).not.toBeInTheDocument();
    expect(screen.queryByRole("tab")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Deactivate" })).toBeEnabled();

    await user.click(await screen.findByRole("button", { name: "Run test" }));
    expect(await screen.findByText("skill-prd-analysis ran on sample input.")).toBeInTheDocument();
  });
});

describe("Skill editor", () => {
  it("blocks Publish until validation errors are fixed, then saves the front matter and bumps the version", async () => {
    const captured: { savedSkill: Record<string, unknown> | null } = { savedSkill: null };
    server.events.on("request:start", async ({ request }) => {
      if (request.method === "PUT" && request.url.includes("/skills/")) {
        captured.savedSkill = (await request.clone().json()) as Record<string, unknown>;
      }
    });
    const { user, router } = renderApp("/skill-library/skill-defect-analysis/edit");

    const description = await screen.findByRole("textbox", { name: /^Description/ });
    await user.clear(description);
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Publish" })).toBeDisabled();
    expect(screen.getByText("Fix 1 validation error first")).toBeInTheDocument();
    await chooseOption(user, screen.getByRole("combobox", { name: /Category/ }), "Testing");

    await user.click(screen.getByRole("button", { name: "Validate" }));
    expect(await screen.findByText("Describe what this skill does.")).toBeInTheDocument();

    await user.type(description, "Cluster defects by root cause.");
    await user.click(screen.getByRole("button", { name: "Publish" }));

    await waitFor(() =>
      expect(router.state.location.pathname).toBe("/skill-library/skill-defect-analysis"),
    );
    expect(await screen.findByText("Defect Analysis v0.4 published.")).toBeInTheDocument();
    expect(captured.savedSkill).toMatchObject({
      version: "v0.4",
      reviewed: true,
      status: "Active",
      category: "Testing",
      description: "Cluster defects by root cause.",
    });
    expect(String(captured.savedSkill?.body)).toContain(
      "description: Cluster defects by root cause.",
    );
    server.events.removeAllListeners();
  });

  it("replaces the SKILL.md with an uploaded .md, and saves it as the body", async () => {
    const requests: string[] = [];
    const captured: { savedSkill: Record<string, unknown> | null } = { savedSkill: null };
    server.events.on("request:start", async ({ request }) => {
      requests.push(`${request.method} ${new URL(request.url).pathname}`);
      if (request.method === "PUT" && request.url.includes("/skills/")) {
        captured.savedSkill = (await request.clone().json()) as Record<string, unknown>;
      }
    });
    const { user } = renderApp("/skill-library/skill-prd-analysis/edit");

    await screen.findByRole("textbox", { name: /^Description/ });
    // A skill has one file: there's no New file, only Upload file.
    expect(screen.queryByRole("button", { name: "New file" })).not.toBeInTheDocument();
    const uploadInput = document.querySelector<HTMLInputElement>('input[type="file"]');
    if (!uploadInput) throw new Error("No upload input");
    await user.upload(uploadInput, new File(["# Replaced skill\n"], "replacement.md"));
    expect(await screen.findByText("SKILL.md replaced with replacement.md.")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /SKILL\.md|replacement/ })).toHaveLength(1);

    await user.click(screen.getByRole("button", { name: "Save Draft" }));
    expect(await screen.findByText("PRD Analysis draft saved.")).toBeInTheDocument();
    expect(String(captured.savedSkill?.body)).toContain("# Replaced skill");
    // The front matter still comes from the settings.
    expect(String(captured.savedSkill?.body)).toContain("name: PRD Analysis");
    expect(requests.some((request) => request.endsWith("/files"))).toBe(false);
    server.events.removeAllListeners();
  });

  it("asks before leaving with unsaved changes", async () => {
    const { user, router } = renderApp("/skill-library/skill-prd-analysis/edit");

    await user.type(await screen.findByRole("textbox", { name: /^Name/ }), " v2");
    await user.click(screen.getByRole("button", { name: "Back" }));
    const dialog = await screen.findByRole("dialog", { name: "Leave without saving?" });
    await user.click(within(dialog).getByRole("button", { name: "Leave" }));

    await waitFor(() =>
      expect(router.state.location.pathname).toBe("/skill-library/skill-prd-analysis"),
    );
  });
});
