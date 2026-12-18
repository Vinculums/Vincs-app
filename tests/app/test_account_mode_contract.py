# -*- coding: utf-8 -*-
from __future__ import annotations

import re
import unittest

from _src import ROOT, func, read

API_TS = read("api")
MAIN_TS = read("main")
FIRSTRUN_TS = read("firstrun")
CONNECT_TS = read("account-connect")
COPY_TS = read("copy")


class RoutingTest(unittest.TestCase):

    def test_계정_모드의_데이터_호출은_통과로로_간다(self):
        call = func(API_TS, "call")
        self.assertIn("accountMode() && !sidecarOnly(path)\n    ? accountCall(path, params, body, at) : localCall(path, params, body, at)", call)
        self.assertIn('new URL("/space/proxy", cfg.base)', API_TS)

    def test_기기의_일은_계정_모드에서도_사이드카가_받는다(self):
        m = re.search(r"const SIDECAR_ONLY = \[([^\]]*)\]", API_TS)
        self.assertIsNotNone(m)
        items = set(re.findall(r'"([^"]+)"', m.group(1)))
        self.assertTrue({"/health", "/connect/", "/sync", "/backup", "/space/"} <= items, items)


class CredentialTest(unittest.TestCase):

    def test_멤버_키는_바디로만_간다(self):
        via = func(API_TS, "viaProxy")
        self.assertIn("token: key", via)
        self.assertIn("Bearer ${cfg.token}", via)
        self.assertNotIn("Bearer ${key}", via)

    def test_개인이면_team_을_안_싣는다(self):
        via = func(API_TS, "viaProxy")
        self.assertIn("...(team ? { team } : {})", via)

    def test_권한_거절로_로그아웃하지_않는다(self):
        acct = func(API_TS, "accountCall")
        i = acct.index('code === "not_authenticated"')
        tail = acct[i:]
        self.assertIn('viaProxy(key, "GET", "/spaces"', tail)
        self.assertLess(tail.index('"/spaces"'), tail.index('"signIn"'))

    def test_로그인과_로그아웃이_캐시된_키를_버린다(self):
        self.assertIn("forgetMemberKey", CONNECT_TS)
        store = CONNECT_TS[CONNECT_TS.index("async function storeKey"):]
        self.assertIn("forgetMemberKey()", store[: store.index("dispatchEvent")])
        forget = CONNECT_TS[CONNECT_TS.index("export function forgetAccount"):]
        self.assertIn("forgetMemberKey()", forget[: forget.index("}")])


class GateTest(unittest.TestCase):

    def test_첫_화면의_고르기가_모드_결정보다_먼저다(self):
        i_conn = MAIN_TS.index("const sidecar = connectSidecar();")
        i_sign = MAIN_TS.index('requireSignIn("first", sidecar)')
        i_wait = MAIN_TS.index("await sidecar;", i_sign)
        i_mode = MAIN_TS.index("await decideDataMode()")
        i_again = MAIN_TS.index('while (mode === "account" && needsSignIn())', i_mode)
        i_route = MAIN_TS.index("route();", i_again)
        i_settle = MAIN_TS.index("await settleChosenMode(sidecar);")
        self.assertLess(i_conn, i_settle)
        self.assertLess(i_settle, i_sign)
        self.assertLess(i_sign, i_wait)
        self.assertLess(i_wait, i_mode)
        self.assertLess(i_mode, i_again)
        settle = func(FIRSTRUN_TS, "settleChosenMode")
        self.assertIn("dataMode.get() !== null) return;", settle)
        self.assertIn("sidecar.then(() => storage.config())", settle)
        self.assertIn("setTimeout(() => r(null), waitMs)", settle)
        self.assertIn('if (conf?.mode_chosen && conf.mode === "local") dataMode.set("local");', settle)
        self.assertLess(i_again, i_route)

    def test_로그인_화면은_사이드카를_기다리지_않고_단추가_기다린다(self):
        self.assertNotIn("await connectSidecar();", MAIN_TS)
        start = FIRSTRUN_TS[FIRSTRUN_TS.index("const start = async"):]
        i_wait = start.index("await sidecar.then(")
        i_ensure = start.index("await ensureSidecar()")
        i_connect = start.index("connectAccount(")
        self.assertLess(i_wait, i_ensure)
        self.assertLess(i_ensure, i_connect)
        self.assertIn("state.textContent = c.localDown;", start[:i_connect])
        ensure = func(API_TS, "ensureSidecar")
        self.assertLess(ensure.index('invoke("sidecar_alive")'), ensure.index('invoke("sidecar_restart")'))
        self.assertIn("if (!alive)", ensure)
        blocks = re.findall(r"\n  firstRun: \{.*?\n  \},", COPY_TS, re.S)
        for block in blocks:
            self.assertIn("localDown:", block)

    def test_첫_화면은_고르기_전에는_닫히지_않는다(self):
        screen = func(FIRSTRUN_TS, "openSignInScreen")
        self.assertNotIn("keydown", screen)
        self.assertNotIn("Escape", screen)
        self.assertEqual(FIRSTRUN_TS.count("close();"), 1)
        self.assertNotIn("offlineCta", FIRSTRUN_TS)
        self.assertNotIn("offlineCta", COPY_TS)

    def test_이_기기는_첫_화면에서만_고르고_설정을_먼저_쓴다(self):
        screen = func(FIRSTRUN_TS, "openSignInScreen")
        self.assertIn('${reason === "first" ? `', screen)
        self.assertIn('id="fr-local"', screen)
        local = FIRSTRUN_TS[FIRSTRUN_TS.index('local.addEventListener("click"'):]
        local = local[: local.index("\n      });")]
        self.assertLess(local.index("await sidecarUp()"), local.index("await chooseThisDevice()"))
        self.assertIn("state.textContent = c.localFailed;", local)
        choose = func(API_TS, "chooseThisDevice")
        self.assertLess(choose.index('storage.setConfig({ mode: "local", mode_chosen: true })'),
                        choose.index('dataMode.set("local")'))
        self.assertIn("return false;", choose[: choose.index('dataMode.set("local")')])

    def test_게이트는_셸에서만_서고_이_기기를_고른_뒤에는_서지_않는다(self):
        body = func(FIRSTRUN_TS, "needsSignIn")
        self.assertIn("IN_SHELL", body)
        self.assertIn("!hasAccount()", body)
        self.assertIn('dataMode.get() !== "local"', body)

    def test_창의_사본이_없어도_설정이_이_기기면_첫_화면이_스스로_닫힌다(self):
        start = FIRSTRUN_TS[FIRSTRUN_TS.index("if (local) {"):]
        auto = start[: start.index('local.addEventListener("click"')]
        self.assertIn("sidecar.then(() => storage.config())", auto)
        self.assertIn('!conf?.mode_chosen || conf.mode !== "local"', auto)
        self.assertIn('finish("this-device")', auto)


class ExistingDataTest(unittest.TestCase):

    def test_고른_적이_없고_이_기기에_작업이_있으면_묻는다(self):
        decide = func(API_TS, "decideDataMode")
        self.assertIn('Promise<DataMode | "ask">', decide)
        chosen = decide.index("conf?.mode_chosen")
        ask = decide.index('if (await localStoreHasData()) return "ask";')
        self.assertLess(chosen, ask)
        tail = decide[ask:]
        self.assertIn('storage.setConfig({ mode: "account" })', tail)
        self.assertNotIn("mode_chosen: true", decide)

    def test_이_기기에_작업이_있으면_로컬로_적고_옮기기를_권한다(self):
        self.assertFalse((ROOT / "app/src/device-graph.ts").exists())
        self.assertNotIn("device-graph", MAIN_TS)
        ask = MAIN_TS[MAIN_TS.index('if (mode === "ask") {'):]
        ask = ask[: ask.index("}")]
        self.assertIn("await chooseThisDevice()", ask)
        self.assertIn("offerMove = true;", ask)
        self.assertLess(MAIN_TS.index("route();"), MAIN_TS.index("m.offerAccountMove()"))
        self.assertIn("deviceFound", FIRSTRUN_TS)

    def test_모드의_정본은_사이드카_설정이다(self):
        decide = func(API_TS, "decideDataMode")
        self.assertLess(decide.index("storage.config()"), decide.index("dataMode.get()"))
        self.assertLess(decide.index("if (!conf)"), decide.index("dataMode.get()"))

    def test_이_기기를_묻는_질문은_이_기기로_간다(self):
        has = func(API_TS, "localStoreHasData")
        self.assertIn('localCall("/domains"', has)
        self.assertIn('localCall("/docs"', has)
        self.assertNotRegex(has, r"[^l]call\(")

    def test_로컬_모드가_보여_줄_것만_센다(self):
        has = func(API_TS, "localStoreHasData")
        self.assertIn('const owner = "tenant:local";', has)
        self.assertNotIn('"user:local"', has)

    def test_스토어를_못_열면_없고_그_밖에_모르면_있다(self):
        has = func(API_TS, "localStoreHasData")
        self.assertRegex(has, r"catch \(e: any\) \{\s*return !e\?\.storeDown;")


if __name__ == "__main__":
    unittest.main()
