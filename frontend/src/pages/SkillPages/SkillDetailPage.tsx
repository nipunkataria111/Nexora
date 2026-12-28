import { useParams } from "react-router";
import { SkillDetailView } from "../../features/skills";
import { SKILL_LIBRARY_PARENT_TRAIL } from "./skillBreadcrumbs";

export default function SkillDetailPage() {
  const { skillId = "" } = useParams();
  return (
    <SkillDetailView
      key={skillId}
      skillId={skillId}
      parentBreadcrumbTrail={SKILL_LIBRARY_PARENT_TRAIL}
    />
  );
}
