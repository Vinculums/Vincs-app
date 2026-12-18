import test from "node:test";
import assert from "node:assert/strict";
import { loadTs } from "./ts-load.mjs";

const { notifyLine, readNotifyStatus, teamNotifyPage } = await loadTs("team-notify.ts");

const copy = {
  notifyOn: (n, f) => `on ${n}${f ? ` failing ${f}` : ""}`,
  notifyOff: "off",
  notifyUnknown: "unknown",
};

test("the status row reads on, off and an unreadable answer", () => {
  assert.equal(notifyLine(readNotifyStatus({ on: true, channels: 3, failing: 0 }), copy), "on 3");
  assert.equal(notifyLine(readNotifyStatus({ on: true, channels: 2, failing: 1 }), copy), "on 2 failing 1");
  assert.equal(notifyLine(readNotifyStatus({ on: false, channels: null, failing: null }), copy), "off");
  assert.equal(notifyLine(readNotifyStatus({ error: "unsupported proxy op" }), copy), "unknown");
  assert.equal(notifyLine(readNotifyStatus(null), copy), "unknown");
  assert.equal(notifyLine(readNotifyStatus({ on: true, channels: -1 }), copy), "on 0");
});

test("the link opens the notifications card of that team on the account page", () => {
  assert.equal(teamNotifyPage("abc-1"), "https://vincs.io/account/?space=abc-1&tab=settings#notifications");
  assert.equal(teamNotifyPage("a b"), "https://vincs.io/account/?space=a%20b&tab=settings#notifications");
});
