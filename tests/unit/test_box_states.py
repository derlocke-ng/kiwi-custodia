"""D2: every box's state from one podman query."""

from __future__ import annotations

import pytest
from kiwi_proxy import paths as proxy_paths
from kiwi_proxy import podman

from kiwi_custodia import boxes, paths, store


@pytest.fixture
def made_box():
    from conftest import make_exit

    return lambda name: store.create(name, distro="fedora", exit_id=make_exit(f"x{name}").id)


def test_states_ask_podman_once(monkeypatch, made_box):
    a, b, c = made_box("a"), made_box("b"), made_box("c")
    calls = []

    def names(prefix):
        calls.append(prefix)
        return {
            paths.box_name(a.id), proxy_paths.gateway_name(a.exit), paths.tunnel_name(a.exit),
            paths.box_name(b.id),  # its gateway is gone
        }  # fmt: skip

    monkeypatch.setattr(podman, "running_names", names, raising=False)
    monkeypatch.setattr(podman, "is_running", lambda n: pytest.fail("asked per box"))
    monkeypatch.setattr(boxes.tunnel, "needed", lambda ex: True)
    got = boxes.states([a, b, c])
    assert calls == [""]
    assert got == {a.id: "running", b.id: "gateway-down", c.id: "stopped"}


def test_a_failed_query_raises(monkeypatch, made_box):
    def broken(prefix):
        raise podman.PodmanError("podman ps failed (fake)")

    monkeypatch.setattr(podman, "running_names", broken, raising=False)
    with pytest.raises(podman.PodmanError):
        boxes.states([made_box("a")])
