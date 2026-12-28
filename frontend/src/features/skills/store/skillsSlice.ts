import { createAsyncThunk, createSlice } from "@reduxjs/toolkit";
import type { SerializedAppError } from "../../../errors";
import type { RootState } from "../../../store/store";
import {
  toRejectedValue,
  type RequestStatus,
  type ThunkConfig,
  unlessRecentlyReceived,
} from "../../../store/thunkHelpers";
import {
  changeSkillStatus,
  createSkill,
  deleteSkill,
  duplicateSkill,
  fetchSkillDetail,
  fetchSkills,
  saveSkill,
} from "../api/skillsApi";
import type {
  CreateSkillFormValues,
  SkillDetail,
  SkillFile,
  SkillSettingsValues,
  SkillStatus,
  SkillSummary,
} from "../types";

interface SkillsState {
  summaries: SkillSummary[];
  listStatus: RequestStatus;
  listError: SerializedAppError | null;
  detailsById: Record<string, SkillDetail>;
  detailStatusById: Record<string, RequestStatus>;
  detailErrorById: Record<string, SerializedAppError>;
}

const initialState: SkillsState = {
  summaries: [],
  listStatus: "idle",
  listError: null,
  detailsById: {},
  detailStatusById: {},
  detailErrorById: {},
};

/** Saves start from the full detail (the SKILL.md and backend-only fields). */
async function getSkillDetail(state: RootState, skillId: string) {
  return state.skills.detailsById[skillId] ?? fetchSkillDetail(skillId);
}

/** Ids already known, so a create or copy with no response body can find the new skill. */
function knownSkillIds(state: RootState): string[] {
  return state.skills.summaries.map((summary) => summary.id);
}

export const loadSkills = createAsyncThunk<SkillSummary[], void, ThunkConfig>(
  "skills/loadList",
  async (_, { rejectWithValue }) => {
    try {
      return await fetchSkills();
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "skills/loadList"));
    }
  },
);

export const loadSkillDetail = createAsyncThunk<SkillDetail, string, ThunkConfig>(
  "skills/loadDetail",
  async (skillId, { rejectWithValue }) => {
    try {
      return await fetchSkillDetail(skillId);
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "skills/loadDetail"));
    }
  },
  { condition: unlessRecentlyReceived("skills", (state, id) => selectSkillDetail(state, id)) },
);

export const addSkill = createAsyncThunk<
  SkillDetail,
  { formValues: CreateSkillFormValues; uploadedFiles: Array<Pick<SkillFile, "name" | "content">> },
  ThunkConfig
>("skills/create", async ({ formValues, uploadedFiles }, { getState, rejectWithValue }) => {
  try {
    return await createSkill(formValues, uploadedFiles, knownSkillIds(getState() as RootState));
  } catch (thrownError) {
    return rejectWithValue(toRejectedValue(thrownError, "skills/create"));
  }
});

export const saveSkillChanges = createAsyncThunk<
  SkillDetail,
  { skillId: string; settings: SkillSettingsValues; files: SkillFile[]; publish: boolean },
  ThunkConfig
>("skills/save", async ({ skillId, settings, files, publish }, { getState, rejectWithValue }) => {
  try {
    const existingSkill = await getSkillDetail(getState() as RootState, skillId);
    return await saveSkill(existingSkill, settings, files, publish);
  } catch (thrownError) {
    return rejectWithValue(toRejectedValue(thrownError, "skills/save"));
  }
});

export const setSkillStatus = createAsyncThunk<
  SkillDetail,
  { skillId: string; status: SkillStatus },
  ThunkConfig
>("skills/setStatus", async ({ skillId, status }, { rejectWithValue }) => {
  try {
    return await changeSkillStatus(skillId, status);
  } catch (thrownError) {
    return rejectWithValue(toRejectedValue(thrownError, "skills/setStatus"));
  }
});

export const copySkill = createAsyncThunk<SkillDetail, string, ThunkConfig>(
  "skills/duplicate",
  async (skillId, { getState, rejectWithValue }) => {
    try {
      return await duplicateSkill(skillId, knownSkillIds(getState() as RootState));
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "skills/duplicate"));
    }
  },
);

export const removeSkill = createAsyncThunk<string, string, ThunkConfig>(
  "skills/remove",
  async (skillId, { rejectWithValue }) => {
    try {
      await deleteSkill(skillId);
      return skillId;
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "skills/remove"));
    }
  },
);

function toSummary(detail: SkillDetail): SkillSummary {
  const { id, name, version, status, description, category, outputFormat, usesCode, updatedAt } =
    detail;
  return { id, name, version, status, description, category, outputFormat, usesCode, updatedAt };
}

function upsertDetail(state: SkillsState, detail: SkillDetail): void {
  state.detailsById[detail.id] = detail;
  state.detailStatusById[detail.id] = "succeeded";
  delete state.detailErrorById[detail.id];
  const existingIndex = state.summaries.findIndex((summary) => summary.id === detail.id);
  if (existingIndex === -1) {
    state.summaries.push(toSummary(detail));
  } else {
    state.summaries[existingIndex] = toSummary(detail);
  }
}

const skillsSlice = createSlice({
  name: "skills",
  initialState,
  reducers: {},
  extraReducers: (builder) => {
    builder
      .addCase(loadSkills.pending, (state) => {
        state.listStatus = "loading";
        state.listError = null;
      })
      .addCase(loadSkills.fulfilled, (state, action) => {
        state.listStatus = "succeeded";
        state.summaries = action.payload;
      })
      .addCase(loadSkills.rejected, (state, action) => {
        state.listStatus = "failed";
        state.listError = action.payload ?? null;
      })
      .addCase(loadSkillDetail.pending, (state, action) => {
        state.detailStatusById[action.meta.arg] = "loading";
      })
      .addCase(loadSkillDetail.fulfilled, (state, action) => upsertDetail(state, action.payload))
      .addCase(loadSkillDetail.rejected, (state, action) => {
        state.detailStatusById[action.meta.arg] = "failed";
        if (action.payload) state.detailErrorById[action.meta.arg] = action.payload;
      })
      .addCase(addSkill.fulfilled, (state, action) => upsertDetail(state, action.payload))
      .addCase(saveSkillChanges.fulfilled, (state, action) => upsertDetail(state, action.payload))
      .addCase(copySkill.fulfilled, (state, action) => upsertDetail(state, action.payload))
      .addCase(setSkillStatus.fulfilled, (state, action) => upsertDetail(state, action.payload))
      .addCase(removeSkill.fulfilled, (state, action) => {
        state.summaries = state.summaries.filter((summary) => summary.id !== action.payload);
        delete state.detailsById[action.payload];
        delete state.detailStatusById[action.payload];
      });
  },
});

export const skillsReducer = skillsSlice.reducer;

export const selectSkillSummaries = (state: RootState) => state.skills.summaries;
export const selectSkillListStatus = (state: RootState) => state.skills.listStatus;
export const selectSkillListError = (state: RootState) => state.skills.listError;
export const selectSkillDetail = (state: RootState, skillId: string) =>
  state.skills.detailsById[skillId] ?? null;
export const selectSkillDetailStatus = (state: RootState, skillId: string) =>
  state.skills.detailStatusById[skillId] ?? "idle";
export const selectSkillDetailError = (state: RootState, skillId: string) =>
  state.skills.detailErrorById[skillId] ?? null;
