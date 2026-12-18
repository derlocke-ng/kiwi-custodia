"""P3: a box can be terminal only — no display, sound, session bus or GPU —
and a box made by an older Kiwi Custodia keeps the desktop."""

from __future__ import annotations

import json

import pytest

from kiwi_custodia import apps, boxes, cli, paths, session, store


@pytest.fixture
def desktop(monkeypatch, tmp_path):
    rt = tmp_path / "xdg_runtime_dir"
    rt.mkdir(exist_ok=True)
    for name in ("wayland-0", "bus", "pipewire-0"):
        (rt / name).touch()
    (rt / "pulse").mkdir(exist_ok=True)
    (rt / "pulse" / "native").touch()
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr(
        session.Path, "is_dir", lambda self: str(self) in ("/dev/dri", "/tmp/.X11-unix")
    )


def _flag(args, name):
    return [args[i + 1] for i, a in enumerate(args) if a == name]


def test_terminal_only_gets_nothing_of_the_desktop(a_box, an_exit, desktop):
    a_box.desktop_access = False
    s = session.current(gpu=True, desktop=False)
    args = boxes.run_args(a_box, an_exit, "gw", "/r", s)
    env = dict(e.split("=", 1) for e in _flag(args, "--env"))
    vols = " ".join(_flag(args, "--volume"))
    for key in (
        "WAYLAND_DISPLAY",
        "DISPLAY",
        "DBUS_SESSION_BUS_ADDRESS",
        "PULSE_SERVER",
        "XAUTHORITY",
    ):
        assert key not in env, key
    for part in ("wayland-0", "/bus:", "pipewire-0", "pulse", ".X11-unix", ".Xauthority"):
        assert part not in vols, part
    assert "--device" not in args, "no GPU either"
    assert "terminal only" in " ".join(s.notes)


def test_with_desktop_access_it_is_as_before(a_box, an_exit, desktop):
    s = session.current(gpu=True, desktop=True)
    args = boxes.run_args(a_box, an_exit, "gw", "/r", s)
    env = dict(e.split("=", 1) for e in _flag(args, "--env"))
    assert env["WAYLAND_DISPLAY"] == "wayland-0" and "DBUS_SESSION_BUS_ADDRESS" in env
    assert _flag(args, "--device") == ["/dev/dri"]


def test_a_box_from_an_older_version_keeps_the_desktop(a_box):
    rec = paths.box_dir(a_box.id) / store.RECORD
    data = json.loads(rec.read_text())
    assert "desktop_access" not in data, "the default is not written: older versions read it"
    assert store.load(a_box.id).desktop_access is True
    a_box.desktop_access = False
    store.save(a_box)
    assert json.loads(rec.read_text())["desktop_access"] is False
    assert store.load(a_box.id).desktop_access is False


def test_the_cli_makes_and_changes_it(an_exit, capsys, monkeypatch):
    monkeypatch.setattr(boxes, "running", lambda b: False)
    assert (
        cli.main(
            [
                "new",
                "t",
                "--distro",
                "fedora",
                "--exit",
                an_exit.name,
                "--terminal-only",
                "--no-start",
            ]
        )
        == 0
    )
    box = store.find_by_name("t")
    assert box.desktop_access is False and "terminal only" in cli.describe(box)
    assert cli.main(["set", "t", "--desktop"]) == 0
    assert store.find_by_name("t").desktop_access is True


def test_terminal_only_is_refused_while_apps_are_in_the_grid(a_box, capsys, monkeypatch):
    monkeypatch.setattr(boxes, "running", lambda b: False)
    a_box.exported = ["org.gnome.gedit"]
    store.save(a_box)
    assert cli.main(["set", a_box.name, "--terminal-only"]) == 1
    assert "app grid" in capsys.readouterr().err
    assert store.load(a_box.id).desktop_access is True


def test_a_terminal_only_box_exports_no_apps(a_box):
    a_box.desktop_access = False
    with pytest.raises(apps.AppError, match="terminal only"):
        apps.export(a_box, "org.gnome.gedit")
