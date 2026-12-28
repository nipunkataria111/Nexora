import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { QuestionText } from "../QuestionText/QuestionText";
import { InputAnswerForm } from "./InputRequestCard";

describe("InputAnswerForm", () => {
  it("unselects a picked answer when it is picked again", async () => {
    const user = userEvent.setup();
    render(
      <InputAnswerForm
        questions={[{ inputId: "i-1", options: ["Distributors/wholesalers", "Not decided"] }]}
        onSubmitAnswers={vi.fn(() => Promise.resolve())}
      />,
    );
    const distributors = screen.getByRole("radio", { name: "Distributors/wholesalers" });

    await user.click(distributors);
    expect(distributors).toBeChecked();
    await user.click(distributors);
    expect(distributors).not.toBeChecked();
    await user.click(screen.getByText("Not decided"));
    expect(screen.getByRole("radio", { name: "Not decided" })).toBeChecked();
    // Picking another answer still just switches to it.
    await user.click(distributors);
    expect(distributors).toBeChecked();
    expect(screen.getByRole("radio", { name: "Not decided" })).not.toBeChecked();
  });
});

describe("InputAnswerForm limited to its options", () => {
  it("offers no text box or attachments, and sends only the pick", async () => {
    const user = userEvent.setup();
    const submit = vi.fn(() => Promise.resolve());
    render(
      <InputAnswerForm
        questions={[{ inputId: "i-1", options: ["eu", "us"], allowsText: false }]}
        onSubmitAnswers={submit}
      />,
    );

    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Attach documents" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Submit information" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Choose an option before submitting.");
    expect(submit).not.toHaveBeenCalled();

    await user.click(screen.getByRole("radio", { name: "us" }));
    await user.click(screen.getByRole("button", { name: "Submit information" }));
    expect(submit).toHaveBeenCalledWith([
      { inputId: "i-1", answer: { selectedOptions: ["us"], response: "", files: [] } },
    ]);
  });
});

describe("InputAnswerForm with several questions", () => {
  /** As many questions as asked for: every other one offers options. */
  function buildQuestions(count: number) {
    return Array.from({ length: count }, (_, position) => ({
      inputId: `i-${position + 1}`,
      ...(position % 2 === 0 ? { options: ["Yes", "No"] } : {}),
    }));
  }

  /** The form under the question on screen, as the conversation and the activity show it. */
  function renderQuestions(count: number, submit = vi.fn(() => Promise.resolve())) {
    const questions = buildQuestions(count);
    const view = (shown: typeof questions) => (
      <InputAnswerForm questions={shown} onSubmitAnswers={submit}>
        {(question, form) => (
          <section aria-label={question.inputId}>
            {question.inputId}
            {form}
          </section>
        )}
      </InputAnswerForm>
    );
    const { rerender } = render(view(questions));
    return { submit, questions, show: (shown: typeof questions) => rerender(view(shown)) };
  }

  const button = (name: string) => screen.getByRole("button", { name });
  const noButton = (name: string) => screen.queryByRole("button", { name });

  it.each([2, 3, 12])(
    "shows %i questions one at a time and submits them together from the last",
    async (count) => {
      const user = userEvent.setup();
      const { submit } = renderQuestions(count);

      for (let position = 1; position <= count; position += 1) {
        expect(screen.getByText(`Question ${position} of ${count}`)).toBeVisible();
        expect(screen.getAllByRole("region")).toHaveLength(1);
        if (position % 2 === 1) await user.click(screen.getByRole("radio", { name: "No" }));
        else await user.type(screen.getByRole("textbox"), `answer ${position}`);
        if (position < count) {
          expect(noButton("Submit information")).not.toBeInTheDocument();
          await user.click(button("Next"));
          expect(submit).not.toHaveBeenCalled();
        }
      }
      expect(noButton("Next")).not.toBeInTheDocument();
      await user.click(button("Submit information"));

      expect(submit).toHaveBeenCalledTimes(1);
      expect(submit).toHaveBeenCalledWith(
        Array.from({ length: count }, (_, position) => ({
          inputId: `i-${position + 1}`,
          answer:
            position % 2 === 0
              ? { selectedOptions: ["No"], response: "", files: [] }
              : { selectedOptions: [], response: `answer ${position + 1}`, files: [] },
        })),
      );
    },
  );

  it("keeps what was filled in when moving back and forth", async () => {
    const user = userEvent.setup();
    renderQuestions(3);

    expect(button("Previous")).toBeDisabled();
    await user.click(screen.getByRole("radio", { name: "Yes" }));
    await user.click(button("Next"));
    // The next question starts empty, whatever the one before it holds.
    expect(screen.getByRole("textbox")).toHaveValue("");
    await user.type(screen.getByRole("textbox"), "from the second");
    await user.click(button("Next"));
    expect(screen.getByRole("radio", { name: "Yes" })).not.toBeChecked();
    await user.click(button("Previous"));
    expect(screen.getByRole("textbox")).toHaveValue("from the second");
    await user.click(button("Previous"));
    expect(screen.getByRole("radio", { name: "Yes" })).toBeChecked();
  });

  it("goes back to the first unanswered question instead of submitting", async () => {
    const user = userEvent.setup();
    const { submit } = renderQuestions(3);

    await user.click(screen.getByRole("radio", { name: "Yes" }));
    await user.click(button("Next"));
    await user.click(button("Next"));
    await user.click(screen.getByRole("radio", { name: "No" }));
    await user.click(button("Submit information"));

    expect(screen.getByText("Question 2 of 3")).toBeVisible();
    expect(screen.getByRole("alert")).toHaveTextContent(/before submitting/);
    expect(submit).not.toHaveBeenCalled();
  });

  it("moves on, and never submits early, when Enter is pressed in a choice", async () => {
    const user = userEvent.setup();
    const { submit } = renderQuestions(2);

    await user.click(screen.getByRole("radio", { name: "Yes" }));
    await user.keyboard("{Enter}");

    expect(submit).not.toHaveBeenCalled();
  });

  it("keeps the answers that weren't sent, with the reason, when sending fails", async () => {
    const user = userEvent.setup();
    let refuse: (reason: Error) => void = () => undefined;
    const submit = vi.fn(
      () => new Promise<void>((_resolve, reject) => (refuse = reject as typeof refuse)),
    );
    const { questions, show } = renderQuestions(3, submit);

    await user.click(screen.getByRole("radio", { name: "Yes" }));
    await user.click(button("Next"));
    await user.type(screen.getByRole("textbox"), "kept");
    await user.click(button("Next"));
    await user.click(screen.getByRole("radio", { name: "No" }));
    await user.click(button("Submit information"));
    // Nothing can change while the answers are on their way.
    expect(button("Previous")).toBeDisabled();

    // The first answer was accepted, so its question is closed; the rest weren't.
    show(questions.slice(1));
    await act(async () => refuse(new Error("offline")));

    expect(screen.getByRole("alert")).toBeVisible();
    expect(screen.getByText("Question 2 of 2")).toBeVisible();
    expect(screen.getByRole("radio", { name: "No" })).toBeChecked();
    await user.click(button("Previous"));
    expect(screen.getByRole("textbox")).toHaveValue("kept");
  });

  it("shows a single question without steps", () => {
    renderQuestions(1);

    expect(screen.queryByText(/Question 1 of/)).not.toBeInTheDocument();
    expect(noButton("Previous")).not.toBeInTheDocument();
    expect(noButton("Next")).not.toBeInTheDocument();
    expect(button("Submit information")).toBeEnabled();
  });
});

describe("QuestionText", () => {
  it("formats a question written in Markdown, part by part", () => {
    render(
      <QuestionText text="### OQ-01 — Who is the sponsor? **Question:** Who decides? **Why it matters:** Owners are TBD." />,
    );

    expect(screen.getByRole("heading", { name: "OQ-01 — Who is the sponsor?" })).toBeVisible();
    expect(screen.getByText("Question:").tagName).toBe("STRONG");
    expect(screen.getByText(/Who decides\?/).tagName).toBe("P");
    expect(screen.queryByText(/###|\*\*/)).not.toBeInTheDocument();
  });

  it("keeps a plain question in bold", () => {
    render(<QuestionText text="Who is your initial target customer channel?" />);

    expect(screen.getByText("Who is your initial target customer channel?").tagName).toBe("STRONG");
  });
});
