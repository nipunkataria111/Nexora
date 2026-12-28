import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as runsApi from "../api/runsApi";
import { useRunSummary } from "./useRunSummary";

const fetchRunSummary = vi.spyOn(runsApi, "fetchRunSummary");

beforeEach(() => {
  vi.useFakeTimers();
  fetchRunSummary.mockReset();
});
afterEach(() => vi.useRealTimers());

async function settle(ms = 0) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

describe("useRunSummary", () => {
  it("shows the written summary", async () => {
    fetchRunSummary.mockResolvedValue({
      status: "succeeded",
      text: "You compared three suppliers.",
    });
    const { result } = renderHook(() => useRunSummary("p", "r"));
    expect(result.current.status).toBe("loading");

    await settle();

    expect(result.current).toEqual({ status: "ready", text: "You compared three suppliers." });
    expect(fetchRunSummary).toHaveBeenCalledWith("p", "r", expect.any(AbortSignal));
  });

  it("keeps reading while the summary is being written, then shows it", async () => {
    fetchRunSummary
      .mockResolvedValueOnce({ status: "pending", text: null })
      .mockResolvedValueOnce({ status: "pending", text: null })
      .mockResolvedValue({ status: "succeeded", text: "Written." });
    const { result } = renderHook(() => useRunSummary("p", "r"));

    await settle();
    expect(result.current.status).toBe("pending");
    await settle(2_000);
    expect(result.current.status).toBe("pending");
    await settle(2_000);
    expect(result.current).toEqual({ status: "ready", text: "Written." });

    await settle(60_000);
    expect(fetchRunSummary).toHaveBeenCalledTimes(3); // it stops reading once it has the text
  });

  it("says a summary is unavailable when it could not be written, and shows nothing for a run without one", async () => {
    fetchRunSummary.mockResolvedValue({ status: "failed", text: null });
    const failed = renderHook(() => useRunSummary("p", "r1"));
    await settle();
    expect(failed.result.current.status).toBe("unavailable");

    fetchRunSummary.mockResolvedValue({ status: "none", text: null });
    const none = renderHook(() => useRunSummary("p", "r2"));
    await settle();
    expect(none.result.current.status).toBe("none");
  });

  it("gives up on a summary that cannot be read after a few tries", async () => {
    fetchRunSummary.mockRejectedValue(new Error("offline"));
    const { result } = renderHook(() => useRunSummary("p", "r"));

    await settle(20_000);

    expect(result.current.status).toBe("unavailable");
    expect(fetchRunSummary).toHaveBeenCalledTimes(3);
  });

  it("gives up on a summary that stays pending for minutes", async () => {
    fetchRunSummary.mockResolvedValue({ status: "pending", text: null });
    const { result } = renderHook(() => useRunSummary("p", "r"));

    await settle(4 * 60_000);

    expect(result.current.status).toBe("unavailable");
  });

  it("stops reading when it is no longer on screen, and does nothing without a project", async () => {
    fetchRunSummary.mockResolvedValue({ status: "pending", text: null });
    const { unmount } = renderHook(() => useRunSummary("p", "r"));
    await settle();
    unmount();
    await settle(60_000);
    expect(fetchRunSummary).toHaveBeenCalledTimes(1);

    fetchRunSummary.mockClear();
    renderHook(() => useRunSummary(null, "r"));
    await settle();
    expect(fetchRunSummary).not.toHaveBeenCalled();
  });
});
