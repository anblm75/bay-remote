"""What the iPad may send into GSPro (ipad_input.py), and who may open its WebSocket. No key
or click reaches Windows here: the injectors are stubbed.

    python -m unittest discover -s tests -t .
"""
import asyncio
import json
import os
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["GSPRO_IPAD_CONFIG"] = str(Path(__file__).parent / "no_such_override.toml")   # defaults only

import ipad_input  # noqa: E402
import ipad_server  # noqa: E402
import websockets  # noqa: E402

PAGE = (ROOT / "ipad.html").read_text(encoding="utf-8")


class Keys(unittest.TestCase):
    def test_every_key_the_page_sends_is_accepted(self):
        calls = re.findall(r"(?:key|startAim)\('([^']+)'(, true)?\)", PAGE)
        self.assertGreater(len(calls), 30)
        for k, ctrl in calls:
            self.assertTrue(ipad_input.key_allowed(k, bool(ctrl), False), (k, ctrl))

    def test_the_numbered_option_cards(self):
        for n in range(1, 10):
            self.assertTrue(ipad_input.key_allowed(str(n)))

    def test_nothing_else_is(self):
        for k, ctrl, shift in (("x", False, False), ("l", False, False), ("m", False, False), ("q", True, False),
                               ("f4", False, False), ("delete", False, False), ("T", False, False),
                               ("t", False, True), ("cmd", False, False), ("hello", False, False),
                               ("", False, False), (None, False, False), (["t"], False, False)):
            self.assertFalse(ipad_input.key_allowed(k, ctrl, shift), (k, ctrl, shift))


class Numbers(unittest.TestCase):
    def test_positions_are_held_inside_the_picture(self):
        c = ipad_input.clean({"type": "minimap_down", "rx": 40, "ry": -3})
        self.assertEqual((c["rx"], c["ry"]), (1.0, 0.0))
        c = ipad_input.clean({"type": "rf_delta", "dnx": 0.25, "dny": -9})
        self.assertEqual((c["dnx"], c["dny"]), (0.25, -1.0))
        self.assertEqual(ipad_input.clean({"type": "win_scroll", "ticks": 5000})["ticks"], 10)

    def test_what_is_not_a_number_is_ignored(self):
        for bad in (float("nan"), float("inf"), "0.5", None):
            self.assertIsNone(ipad_input.clean({"type": "rf_down", "rx": bad}), bad)
        for bad in ([], "key", 3, None):
            self.assertIsNone(ipad_input.clean(bad), bad)


class Socket(unittest.TestCase):
    def talk(self, origin, messages):
        """Open the real handler on a spare port, send the messages, and say which keys it
        would have typed and whether it answered."""
        typed = []

        async def run():
            async with websockets.serve(ipad_server.handler, "127.0.0.1", 0) as server:
                port = list(server.sockets)[0].getsockname()[1]
                kw = {"origin": origin} if origin else {}
                async with websockets.connect("ws://127.0.0.1:%d/" % port, **kw) as ws:
                    try:
                        first = json.loads(await asyncio.wait_for(ws.recv(), 5))
                        for m in messages:
                            await ws.send(json.dumps(m))
                        await asyncio.sleep(0.5)
                        return first["type"]
                    except websockets.ConnectionClosed:
                        return None

        with mock.patch.object(ipad_server, "get_state", lambda: {}), \
             mock.patch.object(ipad_server, "inject_key", lambda k, c=False, s=False: typed.append((k, c))):
            return asyncio.run(run()), typed

    KEYS = [{"type": "key", "key": "t", "ctrl": False, "shift": False},
            {"type": "key", "key": "d"},
            {"type": "key", "key": "m", "ctrl": True, "shift": False}]

    def test_the_ipad_page_types_its_keys_and_no_others(self):
        answered, typed = self.talk("http://127.0.0.1:%d" % ipad_server.HTTP_PORT, self.KEYS)
        self.assertEqual(answered, "state")
        self.assertEqual(typed, [("t", False), ("m", True)])

    def test_a_program_with_no_origin_may_connect(self):
        self.assertEqual(self.talk(None, [])[0], "state")

    def test_another_web_site_is_refused_and_types_nothing(self):
        for origin in ("http://evil.example", "http://127.0.0.1:3000"):
            self.assertEqual(self.talk(origin, self.KEYS), (None, []), origin)


class AimMap(unittest.TestCase):
    """A touch on the iPad's map, as the mouse calls it makes."""
    RECT = {"left": 1000, "top": 500, "width": 200, "height": 400}

    def setUp(self):
        self.calls = []
        self.real_mouse_to = ipad_server._mouse_to
        api = mock.Mock()
        api.mouse_event.side_effect = lambda flag, *_: self.calls.append(
            {ipad_server.win32con.MOUSEEVENTF_LEFTDOWN: "down", ipad_server.win32con.MOUSEEVENTF_LEFTUP: "up"}[flag])
        for name, value in (("win32api", api), ("focus_gspro", lambda: True), ("_mouse_to", self.calls.append),
                            ("_rect_of", lambda *_: self.RECT), ("_minimap_held", False)):
            p = mock.patch.object(ipad_server, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_a_tap_clicks_the_same_place_on_gspros_map(self):
        ipad_server.minimap_down(0.5, 0.25)
        ipad_server.minimap_up()
        self.assertEqual(self.calls, [(1100, 600), "down", "up"])

    def test_a_drag_holds_the_button_and_a_second_finger_does_not_press_again(self):
        ipad_server.minimap_down(0.5, 0.5)
        ipad_server.minimap_down(0.6, 0.5)
        ipad_server.minimap_move(0.75, 0.5)
        ipad_server.minimap_up()
        ipad_server.minimap_move(0.1, 0.1)          # the finger is up: the mouse stays
        self.assertEqual(self.calls, [(1100, 700), "down", (1120, 700), (1150, 700), "up"])

    def test_nothing_is_clicked_when_gspro_cannot_be_brought_to_the_front(self):
        with mock.patch.object(ipad_server, "focus_gspro", lambda: False):
            ipad_server.minimap_down(0.5, 0.5)
            ipad_server.minimap_up()
        self.assertEqual(self.calls, [])

    def test_a_dropped_connection_releases_the_button(self):
        class Gone:
            request = mock.Mock()
            async def send(self, _): pass
            async def __aiter__(self):
                yield json.dumps({"type": "minimap_down", "rx": 0.5, "ry": 0.5})
                raise ConnectionError
        with mock.patch.object(ipad_server, "ws_refusal", lambda ws: None), \
             mock.patch.object(ipad_server, "get_state", lambda: {}):
            asyncio.run(ipad_server.handler(Gone()))
        self.assertEqual(self.calls, [(1100, 700), "down", "up"])

    def test_whole_hole_only_zooms_the_map_out(self):
        typed = []
        with mock.patch.object(ipad_server, "inject_key", typed.append):
            ipad_server.whole_hole()
        self.assertEqual(typed, ["w"] * ipad_server.WHOLE_HOLE_PRESSES)

    def test_the_pointer_lands_on_the_pixel_on_any_desktop(self):
        for left, width, x in ((0, 5760, 1767), (-1920, 5760, -1), (0, 1920, 1919), (-4320, 7200, -4320)):
            sent = []
            size = {ipad_server.win32con.SM_XVIRTUALSCREEN: left, ipad_server.win32con.SM_YVIRTUALSCREEN: 0,
                    ipad_server.win32con.SM_CXVIRTUALSCREEN: width, ipad_server.win32con.SM_CYVIRTUALSCREEN: 1080}
            with mock.patch.object(ipad_server, "win32api", mock.Mock(
                    GetSystemMetrics=size.get, mouse_event=lambda _f, *at: sent.extend(at))):
                self.real_mouse_to((x, 818))
            self.assertEqual((sent[0] * width // 65536 + left, sent[1] * 1080 // 65536), (x, 818))


class Focus(unittest.TestCase):
    """GSPro is brought to the front from a service that is itself in the background."""
    def focus(self, front, exists=True, refuse=False):
        gui = mock.Mock()
        state = {"front": front}
        gui.IsWindow.return_value = exists
        gui.FindWindow.return_value = 7 if exists else 0
        gui.GetForegroundWindow.side_effect = lambda: state["front"]
        gui.SetForegroundWindow.side_effect = OSError("refused") if refuse else lambda h: state.update(front=h)
        with mock.patch.object(ipad_server, "win32gui", gui), mock.patch.object(ipad_server, "_hwnd", 7), \
             mock.patch.object(ipad_server, "win32api", mock.Mock()) as api, mock.patch.object(ipad_server.time, "sleep"):
            return ipad_server.focus_gspro(), api.keybd_event.call_count, ipad_server._hwnd

    def test_already_in_front_is_left_alone(self):
        self.assertEqual(self.focus(front=7), (True, 0, 7))

    def test_behind_another_window_it_is_brought_forward(self):
        self.assertEqual(self.focus(front=3), (True, 2, 7))

    def test_a_refusal_drops_the_input_but_keeps_the_window(self):
        self.assertEqual(self.focus(front=3, refuse=True), (False, 2, 7))

    def test_gspro_closed(self):
        self.assertEqual(self.focus(front=3, exists=False), (False, 0, None))


if __name__ == "__main__":
    unittest.main()
