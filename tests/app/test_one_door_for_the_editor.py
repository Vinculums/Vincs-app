# -*- coding: utf-8 -*-
from __future__ import annotations

import re
import unittest

from _src import ROOT, SRC, braced, read

MAIN = read("main")
VIEW = read("view")
EDITOR = read("doc-editor")
KEYS = read("keys")


class OneGuardTest(unittest.TestCase):

    def test_전역_단축키_핸들러가_공용_판정을_쓴다(self):
        head = MAIN.rindex('document.addEventListener("keydown"', 0,
                           MAIN.index("if (m) setMode(m);"))
        guard = braced(MAIN[head:], 'document.addEventListener("keydown"', inner=True)
        self.assertIn('shortcutsRest("surface", e.target', guard)
        self.assertLess(guard.index("shortcutsRest(\"surface\""),
                        guard.index("if (m) setMode(m);"))

    def test_판정의_구현은_리포에_한_벌뿐이다(self):
        copies = sorted(
            p.relative_to(ROOT).as_posix()
            for p in SRC.rglob("*.ts")
            if re.search(r'tagName\s*===\s*"(INPUT|TEXTAREA)"', p.read_text(encoding="utf-8"))
        )
        self.assertEqual(copies, ["app/src/keys.ts"], f"판정 사본이 늘었다: {copies}")

    def test_공용_판정이_편집면을_본다(self):
        self.assertIn("isContentEditable", KEYS)

    def test_편집_중에도_Esc_는_레일을_닫는다(self):
        onkey = re.sub(r"\s+", " ", braced(VIEW, "const onKey = (e: KeyboardEvent)", inner=True))
        self.assertIn('shortcutsRest("surface", e.target, document.activeElement,'
                      ' docEditorOpen()) && e.key !== "Escape"', onkey)
        self.assertIn("escapeStep(navState(), isFloatPanelOpen())", onkey)


class TeardownReachesTheHandleTest(unittest.TestCase):

    def test_라우터가_문서_열을_비우기_전에_확정한다(self):
        route = braced(MAIN, "async function route()", inner=True)
        self.assertIn("disposeEditorsIn(docpaneBodyEl)", route)
        self.assertLess(route.index("disposeEditorsIn(docpaneBodyEl)"),
                        route.index('docpaneBodyEl.innerHTML = ""'),
                        "비운 뒤에 부르면 확정할 편집기를 이미 못 찾는다")

    def test_레일을_닫을_때_비우기_전에_확정한다(self):
        close = braced(VIEW, "function closeRail()", inner=True)
        self.assertIn("disposeEditorsIn(detail)", close)
        self.assertLess(close.index("disposeEditorsIn(detail)"),
                        close.index('detail.innerHTML = ""'))

    def test_레일을_다시_열_때도_확정한다(self):
        self.assertIn("disposeEditorsIn(detail)", braced(VIEW, "function openRail()", inner=True))
        held = VIEW.index("= createRail(")
        rail_from = VIEW.index("export function createRail(")
        gate = VIEW.index("function openRail()")
        close_body = braced(VIEW, "function closeRail()", inner=True)
        close_from = VIEW.index(close_body)
        for m in re.finditer(r"^\s+detail\.innerHTML\s*=", VIEW, re.M):
            if close_from <= m.start() < close_from + len(close_body):
                continue
            self.assertGreater(m.start(), gate if m.start() > rail_from else held,
                               "openRail 보다 앞에서 레일 내용을 갈아치우는 자리가 생겼다")

    def test_전체폭_승격은_확정을_기다린다(self):
        self.assertIn("await handle.dispose();", VIEW)
        self.assertLess(VIEW.index("await handle.dispose();"),
                        VIEW.index("await openDocSheet({ owner: cfg.owner, docId"))


class ExitsTest(unittest.TestCase):

    DISPOSE = braced(EDITOR[EDITOR.index("const handle: DocEditorHandle = {"):],
                     "dispose: async (discard = false) =>", inner=True)

    def test_dispose_가_대기_중_편집을_버리지_않고_저장한다(self):
        dispose = self.DISPOSE
        self.assertIn("window.clearTimeout(timer)", dispose)
        self.assertIn("await save()", dispose)
        self.assertLess(dispose.index("window.clearTimeout(timer)"), dispose.index("await save()"))

    def test_확정이_편집기_해제보다_먼저다(self):
        dispose = self.DISPOSE
        self.assertLess(dispose.index("await save()"), dispose.index("cm?.destroy()"))

    def test_두_번_불러도_저장이_두_번_안_나간다(self):
        self.assertIn("timer = undefined", self.DISPOSE)


if __name__ == "__main__":
    unittest.main()
