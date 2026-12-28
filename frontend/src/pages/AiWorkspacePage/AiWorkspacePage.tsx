import { lazy, Suspense } from "react";
import { useSearchParams } from "react-router";
import { AiWorkspaceView } from "../../features/aiWorkspace";

// Development builds only: renders the Figma reference scenarios (`?fixture=<name>`) for visual
// comparison. The branch is removed from production builds.
const AiWorkspaceFixtureRoute = import.meta.env.DEV
  ? lazy(() => import("../../features/aiWorkspace/fixtures/AiWorkspaceFixtureRoute"))
  : null;

export default function AiWorkspacePage() {
  const [searchParams] = useSearchParams();
  const fixtureName = searchParams.get("fixture");

  if (AiWorkspaceFixtureRoute && fixtureName) {
    return (
      <Suspense fallback={null}>
        <AiWorkspaceFixtureRoute fixtureName={fixtureName} />
      </Suspense>
    );
  }
  return <AiWorkspaceView />;
}
