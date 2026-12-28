/** Where a tool of an integration comes from, and whether it can run now. */
export interface ToolIntegration {
  id: string;
  name: string;
  /** The viewer could run it now. */
  isAvailable: boolean;
  /** It can be given to an agent: that needs nobody's own account. */
  isAssignable: boolean;
  /** The backend's code for why the viewer can't run it; "" when they can. */
  unavailableReason: string;
}

/** A project tool an agent can call, as `ToolResponse` describes it (only the fields we use). */
export interface ToolSummary {
  id: string;
  name: string;
  description: string;
  effect: string;
  /** Null for a tool defined on the Tools page. */
  integration: ToolIntegration | null;
  enabled: boolean;
  target: string;
  parametersSchema: Record<string, unknown>;
  /** Calls to this tool pause the run until a person approves them. */
  requiresApproval: boolean;
  /** The `UpdateToolRequest` fields as the server sent them, so an update changes nothing else. */
  updateFields: Record<string, unknown>;
}
