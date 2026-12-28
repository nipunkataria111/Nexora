import { nanoid } from "@reduxjs/toolkit";
import type { MemberDraft, ProjectMember } from "../types";

/** A new member row; its role is picked from the backend's roles. */
export function createBlankMember(): MemberDraft {
  return { draftKey: `member-${nanoid()}`, email: "", role: "" };
}

export function toMemberDrafts(members: readonly ProjectMember[]): MemberDraft[] {
  return members.map((member) => ({
    draftKey: member.id,
    email: member.email,
    role: member.role,
  }));
}

export function updateMemberDraft(
  members: readonly MemberDraft[],
  draftKey: string,
  changes: Partial<Pick<MemberDraft, "email" | "role">>,
): MemberDraft[] {
  return members.map((member) =>
    member.draftKey === draftKey ? { ...member, ...changes } : member,
  );
}

export function removeMemberDraft(members: readonly MemberDraft[], draftKey: string) {
  return members.filter((member) => member.draftKey !== draftKey);
}
