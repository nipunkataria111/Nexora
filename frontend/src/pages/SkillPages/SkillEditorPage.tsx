import { useParams } from "react-router";
import { SkillEditorView } from "../../features/skills";
import { SKILL_LIBRARY_PARENT_TRAIL } from "./skillBreadcrumbs";

export default function SkillEditorPage() {
  const { skillId = "" } = useParams();
  // Keyed so switching skills re-seeds the editor form from the newly loaded skill.
  return (
    <SkillEditorView
      key={skillId}
      skillId={skillId}
      parentBreadcrumbTrail={SKILL_LIBRARY_PARENT_TRAIL}
    />
  );
}
