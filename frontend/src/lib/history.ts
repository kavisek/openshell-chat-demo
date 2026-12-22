// The message box's history: Up recalls the messages you sent before, newest first, as
// in a shell. Pure functions, so the component and the tests share them.
import type { Chat } from "./chat.ts";

/** Every message you sent, in every loaded chat, newest first and without repeats. */
export function promptHistory(chats: Chat[]): string[] {
  const sent = chats
    .flatMap((chat) => chat.panels.flatMap((panel) => panel.messages))
    .filter((message) => message.role === "user")
    .sort((a, b) => b.createdAt - a.createdAt);
  const seen = new Set<string>();
  const history: string[] = [];
  for (const message of sent) {
    const content = message.content.trim();
    if (content && !seen.has(content)) {
      seen.add(content);
      history.push(content);
    }
  }
  return history;
}

/**
 * The history position after pressing Up (older) or Down (newer). -1 is the draft you
 * were typing before you started browsing; 0 is the newest message.
 */
export function stepHistory(index: number, direction: "older" | "newer", length: number): number {
  if (direction === "older") return Math.min(index + 1, length - 1);
  return Math.max(index - 1, -1);
}

/**
 * Whether an arrow key should browse the history rather than move the cursor: only with
 * no selection, and only from the first line (Up) or the last line (Down), so moving
 * through a multi-line message still works.
 */
export function browsesHistory(
  value: string,
  selectionStart: number,
  selectionEnd: number,
  direction: "older" | "newer",
): boolean {
  if (selectionStart !== selectionEnd) return false;
  return direction === "older"
    ? !value.slice(0, selectionStart).includes("\n")
    : !value.slice(selectionEnd).includes("\n");
}
