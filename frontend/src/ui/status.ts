// How each status looks. Status never relies on colour alone: every look has an icon and the word itself.

import type { Status } from "../types";

export type Tone = "ok" | "act" | "warn" | "bad" | "draft";
export type IconName = "check" | "dot" | "ring" | "cross" | "clock" | "slash" | "warn";

export const STATUS_LOOK: Record<Status, { tone: Tone; icon: IconName }> = {
  draft: { tone: "draft", icon: "ring" },
  submitted: { tone: "act", icon: "dot" },
  approved: { tone: "ok", icon: "check" },
  rejected: { tone: "bad", icon: "cross" },
  scheduled: { tone: "act", icon: "clock" },
  paid: { tone: "ok", icon: "check" },
  void: { tone: "draft", icon: "slash" },
};

export const TONE_CLASS: Record<Tone, string> = {
  ok: "bg-ok-soft text-ok",
  act: "bg-action-soft text-action",
  warn: "bg-warn-soft text-warn",
  bad: "bg-bad-soft text-bad",
  draft: "bg-faint text-muted",
};
