import type { JournalEvent, JournalStep, RunRequest, RunRequestDocument } from "../types";

/**
 * What the run was asked to do, read from its journal. The person's request is the run's
 * `Instruction`; the AI Workspace appends the attached documents to it as
 * "Attached documents:" followed by `- <name> (document_id: <id>)` lines
 * (`aiWorkspace/documents/documentPipeline.ts`). They are shown apart from the prompt here.
 */

/** Field names the instruction may be journaled under, compared without case. */
const INSTRUCTION_FIELDS = new Set(["instruction", "prompt", "userinput", "userprompt", "request"]);
const DOCUMENTS_HEADING = "Attached documents:";
const DOCUMENT_LINE = /^-\s+(.+?)\s+\(document_id:\s*([^)]+?)\s*\)$/;

function findInstructionField(fields: Record<string, string>): string {
  const key = Object.keys(fields).find(
    (candidate) => INSTRUCTION_FIELDS.has(candidate.toLowerCase()) && fields[candidate].trim(),
  );
  return key ? fields[key] : "";
}

/** Splits the documents list off the end of an instruction. */
export function splitInstruction(instruction: string): RunRequest {
  const lines = instruction.split("\n");
  let headingIndex = -1;
  lines.forEach((line, lineIndex) => {
    if (line.trim() === DOCUMENTS_HEADING) headingIndex = lineIndex;
  });
  const documents =
    headingIndex === -1
      ? []
      : lines.slice(headingIndex + 1).flatMap((line): RunRequestDocument[] => {
          const match = DOCUMENT_LINE.exec(line.trim());
          return match ? [{ name: match[1], documentId: match[2] }] : [];
        });
  if (documents.length === 0) return { prompt: instruction.trim(), documents: [] };
  return { prompt: lines.slice(0, headingIndex).join("\n").trim(), documents };
}

/**
 * The run's request: an instruction field on a run-level event (RunSubmitted, RunStarted), else
 * an instruction variable of the first step, else what the first step's agent was sent.
 * Null when none of them is recorded.
 */
export function findRunRequest(
  runEvents: readonly JournalEvent[],
  firstStep: JournalStep | null,
): RunRequest | null {
  const fromRunEvent = runEvents.map((event) => findInstructionField(event.data)).find(Boolean);
  const fromVariables = firstStep
    ? findInstructionField(
        Object.fromEntries(
          [...firstStep.input, ...firstStep.output].map(({ key, value }) => [key, value]),
        ),
      )
    : "";
  const instruction = fromRunEvent || fromVariables || firstStep?.agentInput[0] || "";
  return instruction.trim() ? splitInstruction(instruction) : null;
}
