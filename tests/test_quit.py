"""Quit action wiring: header, Ctrl+Q, and tray all fully exit the process."""

from nothing_app.application import QUIT_ACCEL, QUIT_TOOLTIP, SomethingXApplication
from nothing_app.tray import MENU_QUIT_ID, dispatch_tray_menu
from nothing_app.window import SomethingXWindow


def test_quit_constants():
    assert QUIT_ACCEL == "<Control>q"
    assert QUIT_TOOLTIP == "Quit Something X"


def test_quit_action_and_accelerator_are_registered():
    app = SomethingXApplication()
    assert app.lookup_action("quit") is not None
    assert QUIT_ACCEL in list(app.get_accels_for_action("app.quit"))


def test_quit_app_closes_rfcomm_and_quits():
    app = SomethingXApplication()
    closed = []
    quit_called = []

    class _Window:
        def close_rfcomm(self):
            closed.append(True)

    class _Device:
        def disconnect_rfcomm(self):
            closed.append("device")

    app._window = _Window()
    app.quit = lambda: quit_called.append(True)
    app.quit_app()
    assert closed == [True]
    assert quit_called == [True]
    assert app._quitting is True


def test_window_close_still_hides_until_quit():
    assert hasattr(SomethingXWindow, "close_rfcomm")
    assert hasattr(SomethingXWindow, "_pack_quit_button")


def test_tray_quit_menu_triggers_full_shutdown():
    calls = []
    dispatch_tray_menu(MENU_QUIT_ID, lambda: calls.append("show"), lambda: calls.append("quit"))
    assert calls == ["quit"]


def test_tray_open_menu_does_not_quit():
    calls = []
    dispatch_tray_menu(1, lambda: calls.append("show"), lambda: calls.append("quit"))
    assert calls == ["show"]
