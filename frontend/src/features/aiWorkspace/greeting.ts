const NOON_HOUR = 12;
const EVENING_HOUR = 18;

export function getTimeOfDayGreeting(now: Date): string {
  const hour = now.getHours();
  if (hour < NOON_HOUR) return "Good morning";
  if (hour < EVENING_HOUR) return "Good afternoon";
  return "Good evening";
}

/** "Michael Lee" → "Michael"; an empty name yields an empty string. */
export function getFirstName(fullName: string): string {
  return fullName.trim().split(/\s+/)[0] ?? "";
}

export function buildWorkspaceGreeting(fullName: string | null, now: Date): string {
  const timeOfDayGreeting = getTimeOfDayGreeting(now);
  const firstName = fullName ? getFirstName(fullName) : "";
  return firstName ? `${timeOfDayGreeting}, ${firstName}.` : `${timeOfDayGreeting}.`;
}
