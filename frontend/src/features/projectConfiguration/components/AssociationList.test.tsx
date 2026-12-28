import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";
import { AssociationList } from "./AssociationList";

function renderList() {
  const router = createMemoryRouter(
    [
      {
        path: "/",
        element: (
          <AssociationList
            label="Project workflows"
            emptyMessage="None"
            items={[
              { id: "w1", title: "Feature to Stories", subtitle: "", openPath: "/workflows/w1" },
              { id: "w2", title: "No page", subtitle: "" },
            ]}
          />
        ),
      },
      { path: "/workflows/:id", element: <p>workflow page</p> },
    ],
    { initialEntries: ["/"] },
  );
  render(<RouterProvider router={router} />);
  return router;
}

describe("AssociationList", () => {
  it("opens a record with an action button instead of a link", async () => {
    const router = renderList();
    const open = screen.getByRole("button", { name: "Open Feature to Stories" });
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Open No page" })).not.toBeInTheDocument();

    await userEvent.setup().click(open);
    await waitFor(() => expect(router.state.location.pathname).toBe("/workflows/w1"));
  });
});
