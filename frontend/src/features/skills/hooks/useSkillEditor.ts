import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router";
import type { SerializedAppError } from "../../../errors";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import { buildSkillDetailPath } from "../skillRoutes";
import {
  loadSkillDetail,
  saveSkillChanges,
  selectSkillDetail,
  selectSkillDetailError,
} from "../store/skillsSlice";
import type { SkillDetail, SkillSettingsValues } from "../types";
import {
  countSettingsErrors,
  validateSkillSettings,
  type SkillSettingsErrors,
} from "./skillValidation";
import { useSkillFileDrafts } from "./useSkillFileDrafts";
import { useSkillTest } from "./useSkillTest";

function toSettings(skill: SkillDetail): SkillSettingsValues {
  return {
    name: skill.name,
    category: skill.category,
    description: skill.description,
  };
}

function settingsSignature(settings: SkillSettingsValues): string {
  return JSON.stringify(settings);
}

export function useSkillEditor(skillId: string) {
  const dispatch = useAppDispatch();
  const navigate = useNavigate();
  const skill = useAppSelector((state) => selectSkillDetail(state, skillId));
  const loadError = useAppSelector((state) => selectSkillDetailError(state, skillId));
  const [settings, setSettings] = useState<SkillSettingsValues | null>(null);
  const [savedSignature, setSavedSignature] = useState("");
  const [hasValidated, setHasValidated] = useState(false);
  const [isSettingsOpen, setIsSettingsOpen] = useState(true);
  const [savingMode, setSavingMode] = useState<"draft" | "publish" | null>(null);
  const [isLeaveConfirmOpen, setIsLeaveConfirmOpen] = useState(false);

  const loadSkill = useCallback(() => {
    void dispatch(loadSkillDetail(skillId));
  }, [dispatch, skillId]);
  useEffect(() => {
    loadSkill();
  }, [loadSkill]);

  // Seed the form once, from the first loaded copy of the skill.
  useEffect(() => {
    if (skill && settings === null) {
      const initialSettings = toSettings(skill);
      setSettings(initialSettings);
      setSavedSignature(settingsSignature(initialSettings));
    }
  }, [settings, skill]);

  const savedFiles = useMemo(() => skill?.files ?? [], [skill?.files]);
  const fileDrafts = useSkillFileDrafts(savedFiles);
  const skillTest = useSkillTest(skill?.id ?? null);

  const settingsErrors: SkillSettingsErrors = useMemo(
    () => (settings ? validateSkillSettings(settings) : {}),
    [settings],
  );
  const errorCount = countSettingsErrors(settingsErrors);
  const isDirty =
    settings !== null && (settingsSignature(settings) !== savedSignature || fileDrafts.isDirty);

  function updateField<TField extends keyof SkillSettingsValues>(
    fieldName: TField,
    fieldValue: SkillSettingsValues[TField],
  ) {
    setSettings((currentSettings) =>
      currentSettings ? { ...currentSettings, [fieldName]: fieldValue } : currentSettings,
    );
  }

  function validate() {
    setHasValidated(true);
    setIsSettingsOpen(true);
    dispatch(
      errorCount === 0
        ? toastShown("Validation passed. The skill is ready to publish.", "success")
        : toastShown(
            `Fix ${errorCount} validation error${errorCount === 1 ? "" : "s"} before activating.`,
            "error",
          ),
    );
  }

  async function save(publish: boolean) {
    if (!settings) return;
    if (publish && errorCount > 0) {
      validate();
      return;
    }
    setSavingMode(publish ? "publish" : "draft");
    try {
      const savedSkill = await dispatch(
        saveSkillChanges({ skillId, settings, files: fileDrafts.files, publish }),
      ).unwrap();
      const nextSettings = toSettings(savedSkill);
      setSettings(nextSettings);
      setSavedSignature(settingsSignature(nextSettings));
      fileDrafts.resetFiles(savedSkill.files);
      dispatch(
        toastShown(
          publish
            ? `${savedSkill.name} ${savedSkill.version} published.`
            : `${savedSkill.name} draft saved.`,
          "success",
        ),
      );
      if (publish) navigate(buildSkillDetailPath(savedSkill.id));
    } catch (rejection) {
      const saveError = rejection as SerializedAppError;
      if (saveError.code === "VALIDATION_ERROR") setHasValidated(true);
      if (saveError.code !== "UNAUTHORIZED") dispatch(toastShown(saveError.message, "error"));
    } finally {
      setSavingMode(null);
    }
  }

  function leave() {
    navigate(buildSkillDetailPath(skillId));
  }

  return {
    skill,
    settings,
    isLoading: settings === null || !fileDrafts.isReady,
    isNotFound: loadError?.code === "NOT_FOUND",
    loadErrorMessage: loadError?.message ?? null,
    updateField,
    /** Field errors are only shown once the user has asked to validate (or tried to activate). */
    visibleErrors: hasValidated ? settingsErrors : {},
    errorCount,
    hasValidated,
    isSettingsOpen,
    toggleSettings: () => setIsSettingsOpen((wasOpen) => !wasOpen),
    isDirty,
    fileDrafts,
    ...skillTest,
    validate,
    savingMode,
    saveDraft: () => void save(false),
    publish: () => void save(true),
    goBack: () => (isDirty ? setIsLeaveConfirmOpen(true) : leave()),
    isLeaveConfirmOpen,
    keepEditing: () => setIsLeaveConfirmOpen(false),
    confirmLeave: leave,
  };
}
