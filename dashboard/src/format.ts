export function label(value: string): string {
  const names: Record<string, string> = { sim: "Simulator", info: "Info only" };
  const text = names[value] ?? value.replaceAll("_", " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** The API sends UTC without a zone suffix. */
export function formatTime(utc: string): string {
  return new Date(`${utc}Z`).toLocaleString(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  });
}
