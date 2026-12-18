# -*- coding: utf-8 -*-
from __future__ import annotations

import re
import unittest

from _src import braced, func, read

STORE = read("storage-mode")
API = read("api")
SETTINGS = read("settings")
VITE = read("vite.config")
MAIN_RS = read("main.rs")
CAPS = read("capabilities")


class RoutingTest(unittest.TestCase):

    def test_저장_호출은_늘_사이드카로_간다(self):
        block = braced(API, "export const storage = {")
        self.assertNotIn(" call(", block)
        for path in ('"/config"', '"/config/inspect"', '"/sync/push-all"',
                     '"/sync/pull-all"', "`/jobs/${id}`"):
            self.assertIn(path, block)
        self.assertIn('"/config"', API[API.index("const SIDECAR_ONLY"):][:200])

    def test_옮기기의_진행은_사이드카_잡에서_읽는다(self):
        polls = re.findall(r"pollJob\((.*?)\);", STORE, re.S)
        self.assertGreaterEqual(len(polls), 4)
        for args in polls:
            self.assertIn("status: storage.job", args)

    def test_브라우저_dev_프록시가_설정을_넘긴다(self):
        self.assertIn('"|config|shutdown"', VITE)


class NoLossTest(unittest.TestCase):

    def test_수가_안_맞으면_모드를_안_바꾼다(self):
        body = func(STORE, "turnOn")
        switch = body.index('storage.setConfig({ mode: "local", mode_chosen: true })')
        self.assertLess(body.index("Number(r.missing) > 0"), switch)
        self.assertLess(switch, body.index('dataMode.set("local")'))
        move = func(STORE, "moveDeviceIntoAccount")
        self.assertRegex(move, r"if \(Number\(r\.missing\) > 0\) return \{ ok: false")
        self.assertNotIn("setConfig", move)
        off = func(STORE, "askTurnOff")
        go = off[off.index('go.addEventListener("click"'):]
        gate = go.index("if (!moved.ok)")
        switch = go.index('storage.setConfig({ mode: "account", mode_chosen: true })')
        self.assertLess(gate, switch)
        self.assertLess(switch, go.index('dataMode.set("account")'))

    def test_옮기기는_설정의_끄기_판_하나에만_있다(self):
        for name in ("firstrun", "signin-chip", "main"):
            src = read(name)
            self.assertNotIn("moveDeviceIntoAccount", src)
            self.assertNotIn("pushAll", src)
            self.assertNotIn('mode: "account"', src)
        offer = func(STORE, "offerAccountMove")
        self.assertIn('openSettings("storage")', offer)
        draw = func(STORE, "draw")
        tail = draw[draw.index("if (offerAccount && change)"):]
        self.assertIn('c.dataset.pick === "account"', tail)

    def test_연결_해제는_이_기기를_고른_것으로_적는다(self):
        disc = SETTINGS[SETTINGS.index('acctBox.querySelector("#acct-disc")!'):]
        disc = disc[: disc.index("});")]
        self.assertLess(disc.index("forgetAccount()"), disc.index("await chooseThisDevice()"))

    def test_옮기지_않고_끄기는_설정을_먼저_쓰고_아무것도_옮기지_않는다(self):
        body = func(STORE, "askTurnOff")
        keep = body[body.index('keep.addEventListener("click"'):]
        keep = keep[: keep.index('go.addEventListener("click"')]
        self.assertLess(keep.index('storage.setConfig({ mode: "account", mode_chosen: true })'),
                        keep.index('dataMode.set("account")'))
        self.assertNotIn("pushAll", keep)
        self.assertNotIn("data_path", keep)

    def test_전량이_아닌_받기는_모드를_안_바꾼다(self):
        body = func(STORE, "turnOn")
        self.assertLess(body.index('r.docs_mode !== "everything"'),
                        body.index('storage.setConfig({ mode: "local", mode_chosen: true })'))

    def test_폴더를_먼저_열고_그다음에_받는다(self):
        body = func(STORE, "turnOn")
        self.assertLess(body.index("useFolder("), body.index("storage.pullAll("))
        self.assertIn("restartSidecar()", func(STORE, "useFolder"))

    def test_위험한_폴더는_확인해야_받는다(self):
        self.assertIn("accept_risk: acceptRisk", func(STORE, "useFolder"))
        self.assertIn('r.error === "risky_folder"', func(STORE, "useFolder"))


class ShellTest(unittest.TestCase):

    def test_재기동_명령이_등록돼_있다(self):
        handler = MAIN_RS[MAIN_RS.index("generate_handler!["):][:400]
        self.assertIn("sidecar_restart", handler)
        self.assertIn('invoke("sidecar_restart")', API)

    def test_사이드카에_데이터_경로를_박지_않는다(self):
        spawn = MAIN_RS[MAIN_RS.index("fn spawn_sidecar("):]
        spawn = spawn[: spawn.index("\n}\n")]
        self.assertNotIn('"--data"', spawn)

    def test_끄기_전에_부탁하고_끝난_것을_보고_띄운다(self):
        body = MAIN_RS[MAIN_RS.index("async fn sidecar_restart("):]
        body = body[: body.index("\n}\n")]
        self.assertLess(body.index("request_shutdown("), body.index("wait_exit("))
        self.assertLess(body.index("wait_exit("), body.index("spawn_sidecar("))

    def test_폴더_고르기_권한(self):
        self.assertIn('"dialog:default"', CAPS)
        self.assertIn('"plugin:dialog|open"', STORE)


if __name__ == "__main__":
    unittest.main()
