// Tests for the message box's history (the Up and Down keys).
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { type Chat, type Message, newChat } from "../src/lib/chat.ts";
import { browsesHistory, promptHistory, stepHistory } from "../src/lib/history.ts";

function message(role: Message["role"], content: string, createdAt: number): Message {
  return { id: `${role}-${createdAt}`, role, content, createdAt };
}

function chatWith(left: Message[], right: Message[] = []): Chat {
  const chat = newChat();
  chat.panels[0].messages = left;
  chat.panels[1].messages = right;
  return chat;
}

describe("promptHistory", () => {
  test("lists the messages you sent, newest first, across chats", () => {
    const older = chatWith([message("user", "Is 221 prime?", 1), message("assistant", "No.", 2)]);
    const newer = chatWith([message("user", "What OS is this?", 3), message("user", "  And the kernel?  ", 5)]);
    assert.deepEqual(promptHistory([older, newer]), ["And the kernel?", "What OS is this?", "Is 221 prime?"]);
  });

  test("lists a message sent to both panels once", () => {
    const both = chatWith([message("user", "hi", 1)], [message("user", "hi", 1)]);
    assert.deepEqual(promptHistory([both]), ["hi"]);
  });

  test("keeps only the newest copy of a repeated message", () => {
    const chat = chatWith([message("user", "retry me", 1), message("user", "other", 2), message("user", "retry me", 3)]);
    assert.deepEqual(promptHistory([chat]), ["retry me", "other"]);
  });

  test("is empty with no sent messages, and skips chats whose panels haven't loaded", () => {
    assert.deepEqual(promptHistory([newChat(), { ...newChat(), panels: [] }]), []);
  });
});

describe("stepHistory", () => {
  test("Up walks back to the oldest message and stops there", () => {
    assert.equal(stepHistory(-1, "older", 3), 0);
    assert.equal(stepHistory(1, "older", 3), 2);
    assert.equal(stepHistory(2, "older", 3), 2);
  });

  test("Down walks forward, then back to the draft", () => {
    assert.equal(stepHistory(2, "newer", 3), 1);
    assert.equal(stepHistory(0, "newer", 3), -1);
    assert.equal(stepHistory(-1, "newer", 3), -1);
  });

  test("Up does nothing with an empty history", () => {
    assert.equal(stepHistory(-1, "older", 0), -1);
  });
});

describe("browsesHistory", () => {
  test("Up browses from anywhere on the first line", () => {
    assert.equal(browsesHistory("", 0, 0, "older"), true);
    assert.equal(browsesHistory("one line", 4, 4, "older"), true);
    assert.equal(browsesHistory("first\nsecond", 3, 3, "older"), true);
  });

  test("Up moves the cursor instead below the first line", () => {
    assert.equal(browsesHistory("first\nsecond", 8, 8, "older"), false);
  });

  test("Down browses only from the last line", () => {
    assert.equal(browsesHistory("first\nsecond", 8, 8, "newer"), true);
    assert.equal(browsesHistory("first\nsecond", 2, 2, "newer"), false);
  });

  test("never browses with text selected", () => {
    assert.equal(browsesHistory("select me", 0, 6, "older"), false);
    assert.equal(browsesHistory("select me", 0, 6, "newer"), false);
  });
});
