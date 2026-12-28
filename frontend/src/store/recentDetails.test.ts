import { describe, expect, it } from "vitest";
import { createRecentDetails, RECENT_DETAIL_MS } from "./recentDetails";

function setUp() {
  let currentTime = 1_000;
  const recentDetails = createRecentDetails(() => currentTime);
  const dispatch = recentDetails.middleware({
    dispatch: (action) => action,
    getState: () => ({}),
  })((action) => action) as (action: unknown) => unknown;
  return {
    recentDetails,
    dispatch,
    advance: (ms: number) => {
      currentTime += ms;
    },
  };
}

const fulfilled = (type: string, payload: unknown) => ({
  type,
  payload,
  meta: { requestStatus: "fulfilled" },
});

describe("createRecentDetails", () => {
  it("remembers records the server returned, for 30 seconds", () => {
    const { recentDetails, dispatch, advance } = setUp();
    dispatch(fulfilled("workflows/saveSteps/fulfilled", { id: "wf-1" }));

    expect(recentDetails.isRecent("workflows", "wf-1")).toBe(true);
    expect(recentDetails.isRecent("agents", "wf-1")).toBe(false);
    advance(RECENT_DETAIL_MS);
    expect(recentDetails.isRecent("workflows", "wf-1")).toBe(false);
  });

  it("ignores lists, failures and untracked slices, and forgets everything on a project switch", () => {
    const { recentDetails, dispatch } = setUp();
    dispatch(fulfilled("workflows/loadList/fulfilled", [{ id: "wf-1" }]));
    dispatch({ type: "workflows/loadDetail/rejected", payload: { id: "wf-2" }, meta: {} });
    dispatch(fulfilled("llmConfigurations/loadDetail/fulfilled", { id: "llm-1" }));
    expect(recentDetails.isRecent("workflows", "wf-1")).toBe(false);
    expect(recentDetails.isRecent("workflows", "wf-2")).toBe(false);

    dispatch(fulfilled("agents/loadDetail/fulfilled", { id: "agent-1" }));
    dispatch({ type: "projects/activeProjectChanged", payload: "project-2" });
    expect(recentDetails.isRecent("agents", "agent-1")).toBe(false);
  });
});
