import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { Provider } from "react-redux";
import { describe, expect, it } from "vitest";
import { server } from "../../../test/server";
import { createAppStore } from "../../../store/store";
import { useAppSelector } from "../../../store/hooks";
import { activeProjectChanged } from "../../projects";
import { toSkillReference } from "../api/agentsApi";
import { loadAgentDetail, selectAgentDetail } from "../store/agentsSlice";
import { SkillPreloadButton } from "./SkillPreloadButton";

const AGENT_PATH = "*/projects/p1/agents/a1";

async function setup(patchStatus: number) {
  const patches: { path: string; body: unknown }[] = [];
  server.use(
    http.get(AGENT_PATH, () => HttpResponse.json({ id: "a1", name: "Agent", status: "active" })),
    http.get(`${AGENT_PATH}/skills`, () =>
      HttpResponse.json({ items: [{ skillId: "s1", scope: "library", name: "Law" }] }),
    ),
    http.get(`${AGENT_PATH}/tools`, () => HttpResponse.json({ toolIds: [] })),
    http.patch(`${AGENT_PATH}/skills/:skillId`, async ({ request }) => {
      patches.push({ path: new URL(request.url).pathname, body: await request.json() });
      return patchStatus === 204
        ? new HttpResponse(null, { status: 204 })
        : HttpResponse.json({ title: "Forbidden" }, { status: patchStatus });
    }),
  );
  const store = createAppStore();
  store.dispatch(activeProjectChanged("p1"));
  await store.dispatch(loadAgentDetail("a1")).unwrap();

  function Harness() {
    const skill = useAppSelector((state) => selectAgentDetail(state, "a1"))?.skills[0];
    return skill ? <SkillPreloadButton agentId="a1" skill={skill} /> : null;
  }
  render(
    <Provider store={store}>
      <Harness />
    </Provider>,
  );
  const button = screen.getByRole("button", { name: "Preload skill Law" });
  return { button, patches, user: userEvent.setup() };
}

describe("SkillPreloadButton", () => {
  it("reads the attachment's setting, off when the backend sends none", () => {
    const attached = { skillId: "s1", scope: "library", name: "Law" };
    expect(toSkillReference(attached, []).preload).toBe(false);
    expect(toSkillReference({ ...attached, preload: true }, []).preload).toBe(true);
  });

  it("turns preload on and off, sending only the flag", async () => {
    const { button, patches, user } = await setup(204);
    expect(button).toHaveAttribute("aria-pressed", "false");

    await user.click(button);
    await waitFor(() => expect(button).toHaveAttribute("aria-pressed", "true"));
    expect(button).toHaveTextContent("Preload: On");

    await user.click(button);
    await waitFor(() => expect(button).toHaveAttribute("aria-pressed", "false"));
    expect(patches.map((patch) => patch.body)).toEqual([{ preload: true }, { preload: false }]);
    expect(patches[0].path).toMatch(/\/projects\/p1\/agents\/a1\/skills\/s1$/);
  });

  it("keeps the old setting when the save is refused", async () => {
    const { button, patches, user } = await setup(403);
    await user.click(button);
    await waitFor(() => expect(button).toBeEnabled());
    expect(patches).toHaveLength(1);
    expect(button).toHaveAttribute("aria-pressed", "false");
    expect(button).toHaveTextContent("Preload: Off");
  });
});
