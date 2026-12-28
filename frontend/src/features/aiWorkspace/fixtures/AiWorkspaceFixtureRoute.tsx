import { AiWorkspaceView } from "../components/AiWorkspaceView/AiWorkspaceView";
import { AiWorkspaceFixtureView } from "./AiWorkspaceFixtureView";
import { isFigmaScenarioName } from "./figmaReferenceScenarios";

interface AiWorkspaceFixtureRouteProps {
  fixtureName: string;
}

/** Picks the scenario named in the URL; an unknown name shows the real, connected workspace. */
export default function AiWorkspaceFixtureRoute({ fixtureName }: AiWorkspaceFixtureRouteProps) {
  return isFigmaScenarioName(fixtureName) ? (
    <AiWorkspaceFixtureView scenarioName={fixtureName} />
  ) : (
    <AiWorkspaceView />
  );
}
