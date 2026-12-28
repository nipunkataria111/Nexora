import { combineReducers, type UnknownAction } from "@reduxjs/toolkit";
import { authReducer, loadSession, sessionCleared } from "../auth/authSlice";
import { authorizationReducer } from "../authorization/authorizationSlice";
import { agentsReducer } from "../features/agents/store/agentsSlice";
import { aiWorkspaceReducer } from "../features/aiWorkspace/store/aiWorkspaceSlice";
import { integrationsReducer } from "../features/integrations/store/integrationsSlice";
import { llmConfigurationsReducer } from "../features/llmConfigurations/store/llmConfigurationsSlice";
import { notificationsReducer } from "../features/notifications/store/notificationsSlice";
import { projectConfigurationReducer } from "../features/projectConfiguration/store/projectConfigurationSlice";
import { projectsReducer } from "../features/projects/store/projectsSlice";
import { skillsReducer } from "../features/skills/store/skillsSlice";
import { usersRolesReducer } from "../features/usersRoles/store/usersRolesSlice";
import { workflowsReducer } from "../features/workflows/store/workflowsSlice";

const combinedReducer = combineReducers({
  auth: authReducer,
  authorization: authorizationReducer,
  notifications: notificationsReducer,
  projects: projectsReducer,
  llmConfigurations: llmConfigurationsReducer,
  skills: skillsReducer,
  agents: agentsReducer,
  workflows: workflowsReducer,
  aiWorkspace: aiWorkspaceReducer,
  projectConfiguration: projectConfigurationReducer,
  usersRoles: usersRolesReducer,
  integrations: integrationsReducer,
});

type RootReducerState = ReturnType<typeof combinedReducer>;

/** An explicit sign-out wipes feature state; session expiry preserves in-memory work for reauth. */
export function rootReducer(
  state: RootReducerState | undefined,
  action: UnknownAction,
): RootReducerState {
  if (
    loadSession.fulfilled.match(action) &&
    state?.auth.expiredUserId &&
    state.auth.expiredUserId !== action.payload.user.id
  ) {
    return combinedReducer(undefined, action);
  }
  if (sessionCleared.match(action)) {
    return combinedReducer(undefined, action);
  }
  return combinedReducer(state, action);
}
