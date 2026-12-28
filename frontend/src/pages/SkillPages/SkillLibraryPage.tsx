import { SkillLibraryView } from "../../features/skills";
import { SKILL_LIBRARY_LIST_TRAIL } from "./skillBreadcrumbs";

export default function SkillLibraryPage() {
  return <SkillLibraryView breadcrumbTrail={SKILL_LIBRARY_LIST_TRAIL} />;
}
