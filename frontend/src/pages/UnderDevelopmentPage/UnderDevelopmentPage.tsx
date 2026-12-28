import { UnderDevelopment } from "../../components/UnderDevelopment";
import { PageHeader } from "../../layouts/AppShell/PageHeader";
import { findNavigationItem } from "../../layouts/AppShell/navigation";
import { UNDER_DEVELOPMENT_MESSAGE } from "./underDevelopmentCopy";

interface UnderDevelopmentPageProps {
  navigationItemId: string;
}

/** Placeholder for nav destinations whose screens haven't been built yet. */
export default function UnderDevelopmentPage({ navigationItemId }: UnderDevelopmentPageProps) {
  const { label, breadcrumbTrail } = findNavigationItem(navigationItemId);

  return (
    <>
      <PageHeader breadcrumbTrail={breadcrumbTrail} title={label} />
      <UnderDevelopment message={UNDER_DEVELOPMENT_MESSAGE} />
    </>
  );
}
