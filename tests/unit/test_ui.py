"""The window's notice for newer snapshots: what it says, ✕ until the news
changes, and Import (not while a box runs). Needs a display: run it through
kiwi-fox's docs/plan/tools/gui-tests-headless.sh, as the other apps' UI tests."""

from __future__ import annotations

import types

import pytest

gi = pytest.importorskip("gi", exc_type=ImportError)
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

pytestmark = pytest.mark.skipif(not Gtk.init_check(), reason="no display; GTK cannot initialise")


@pytest.fixture(scope="module", autouse=True)
def _adw():
    Adw.init()


def _window(boxes_here, relations, running=()):
    """The window's notice methods on a stand-in with just what they use."""
    from kiwi_custodia.ui import window as w
    from kiwi_custodia.ui.notice import Notice

    fake = types.SimpleNamespace(
        _relations=relations,
        _state={b.id: "running" for b in boxes_here if b.name in running},
        notice=Notice(),
        toasts=[],
        alerts=[],
        changed=0,
    )
    fake._box = lambda bid: next((b for b in boxes_here if b.id == bid), None)
    fake._newer = lambda: w.Window._newer(fake)
    fake._tell_newer = lambda: w.Window._tell_newer(fake)
    fake._import_newer = lambda: w.Window._import_newer(fake)
    fake._toast = fake.toasts.append
    fake._alert = lambda heading, body: fake.alerts.append((heading, body))

    def changed():
        fake.changed += 1

    fake._snapshots_changed = changed
    return fake


def _rel(state, head="s1"):
    from kiwi_proxy.snapshots import Relation

    head_meta = types.SimpleNamespace(id=head) if head else None
    return Relation(state, head_meta, [head_meta] if head_meta else [])


def test_the_notice_says_imports_and_leaves_running_boxes(monkeypatch):
    from kiwi_custodia import snapshots as box_snapshots
    from kiwi_custodia.ui import window as w
    from kiwi_custodia.ui import worker

    dev = types.SimpleNamespace(id="b1", name="dev")
    web = types.SimpleNamespace(id="b2", name="web")
    mine = types.SimpleNamespace(id="b3", name="mine")
    fake = _window(
        [dev, web, mine],
        {"b1": _rel("folder_newer"), "b2": _rel("folder_newer", "s2"), "b3": _rel("diverged")},
        running=("web",),
    )
    fake._tell_newer()
    assert fake.notice.shown
    assert fake.notice.label.get_text() == "2 newer snapshots in your folder: dev, web"

    fake.notice.close.emit("clicked")
    fake._tell_newer()
    assert not fake.notice.shown, "dismissed until the news changes"
    fake._relations["b1"] = _rel("folder_newer", "s9")
    fake._tell_newer()
    assert fake.notice.shown, "a newer snapshot again is news"

    restored = []
    monkeypatch.setattr(
        box_snapshots, "restore", lambda bid, sid: restored.append((bid, sid)) or dev
    )
    monkeypatch.setattr(worker, "run", lambda work, done, failed=None: done(work()))
    fake.notice.button.emit("clicked")
    assert restored == [("b1", "s9")], "a running box and one changed on both sides are left"
    assert fake.toasts == ["Imported dev; web is running: stop, then import"]
    assert fake.changed == 1 and not fake.notice.shown
    assert w.notice_text(list("abcde")) == "5 newer snapshots in your folder: a, b, c and 2 more"


def test_nothing_newer_says_nothing():
    fake = _window([types.SimpleNamespace(id="b1", name="dev")], {"b1": _rel("same")})
    fake.notice.say("old news")
    fake._tell_newer()
    assert not fake.notice.shown


def test_the_box_dialog_offers_terminal_only(a_box):
    from kiwi_custodia.ui.dialogs import BoxEditor

    Adw.init()
    ed = BoxEditor(a_box, lambda b: None)
    assert ed.desktop_row.get_active() and ed.gpu_row.get_sensitive()
    ed.desktop_row.set_active(False)
    assert not ed.gpu_row.get_sensitive(), "terminal only passes no GPU in"


def test_a_box_whose_exit_is_gone_gets_no_other_by_itself(a_box):
    from kiwi_proxy import exits
    from kiwi_proxy.models import Endpoint

    from kiwi_custodia import store
    from kiwi_custodia.ui.dialogs import BoxEditor

    Adw.init()
    other = exits.create("other-exit", Endpoint(host="10.64.0.9", port=1080))
    gone = a_box.exit
    exits.delete(gone)
    ed = BoxEditor(a_box, lambda b: None)
    assert ed.exit_picker.selected_id is None
    ed._on_save()
    assert ed.error.get_revealed() and store.load(a_box.id).exit == gone
    ed.exit_picker.reload()
    assert ed.exit_picker.selected_id is None
    ed.exit_picker.row.set_selected(0)
    assert ed.exit_picker.selected_id == other.id


@pytest.mark.parametrize("answer", ["restore", "fresh", "cancel"])
def test_a_box_whose_system_is_gone_is_asked_about(a_box, monkeypatch, answer):
    from kiwi_custodia import boxes
    from kiwi_custodia import snapshots as box_snapshots
    from kiwi_custodia.ui import window as w
    from kiwi_custodia.ui import worker

    if not box_snapshots.available():
        pytest.skip("kiwi-proxy without snapshots")
    Adw.init()
    metas = [
        types.SimpleNamespace(id="aside", created="2026-12-20T10:00:00+00:00", aside=True),
        types.SimpleNamespace(id="s7", created="2026-12-19T10:00:00+00:00", aside=False),
    ]
    monkeypatch.setattr(box_snapshots.snap, "history", lambda kind, bid: metas)
    monkeypatch.setattr(box_snapshots.snap, "when_text", lambda c: "yesterday 11:00")
    monkeypatch.setattr(worker, "run", lambda work, done, failed=None: done(work()))
    did, shown = [], []
    monkeypatch.setattr(
        box_snapshots, "restore", lambda b, sid: did.append(("restore", sid)) or a_box
    )
    monkeypatch.setattr(boxes, "reset", lambda b: did.append(("reset", b.name)))
    monkeypatch.setattr(Adw.AlertDialog, "present", lambda self, parent: shown.append(self))
    fake = types.SimpleNamespace(
        _snapshots_changed=lambda: None,
        _start_now=lambda b, then: did.append(("start", b.name)),
        _alert=lambda *a: did.append(("alert", a)),
    )
    w.Window._ask_system_gone(fake, a_box)
    (dialog,) = shown
    assert a_box.name in dialog.get_heading() and "yesterday 11:00" in dialog.get_body()
    assert did == [], "nothing before the answer"
    dialog.emit("response", answer)
    assert (
        did
        == {
            "restore": [("restore", "s7"), ("start", a_box.name)],
            "fresh": [("reset", a_box.name), ("start", a_box.name)],
            "cancel": [],
        }[answer]
    )

    metas.clear()
    w.Window._ask_system_gone(fake, a_box)
    assert not shown[-1].has_response("restore") and shown[-1].has_response("fresh")


def test_stop_all_stops_every_box_it_can_and_names_the_others(monkeypatch):
    """One box that could not be saved stopped the stop: the rest kept running, unsaid."""
    from kiwi_custodia import boxes, store
    from kiwi_custodia.ui import window as w
    from kiwi_custodia.ui import worker

    boxes_ = [types.SimpleNamespace(id=f"b{i}", name=n) for i, n in enumerate(("a", "b", "c"))]
    stopped = []

    def stop(box):
        if box.name == "b":
            raise boxes.BoxError("could not keep the box's contents: disk full")
        stopped.append(box.name)

    monkeypatch.setattr(store, "list_boxes", lambda: boxes_)
    monkeypatch.setattr(boxes, "running", lambda box: True)
    monkeypatch.setattr(boxes, "stop", stop)
    monkeypatch.setattr(worker, "run", lambda work, done, failed=None: done(work()))
    fake = types.SimpleNamespace(toasts=[], alerts=[], refresh=lambda: None)
    fake._toast = fake.toasts.append
    fake._alert = lambda heading, body: fake.alerts.append((heading, body))
    w.Window._stop_all(fake)
    assert stopped == ["a", "c"]
    assert fake.alerts == [
        ("Some boxes are still running",
         "They could not be saved, so they were not stopped:\nb: could not keep the box's contents: disk full"),
    ]  # fmt: skip
    assert "Every box is stopped" not in fake.toasts


def test_a_box_whose_folder_was_not_checked_starts_and_says_so(a_box, monkeypatch):
    from kiwi_custodia import snapshots as box_snapshots
    from kiwi_custodia.ui import window as w
    from kiwi_custodia.ui import worker

    if not box_snapshots.available():
        pytest.skip("kiwi-proxy without snapshots")
    monkeypatch.setattr(box_snapshots, "_settings", lambda: types.SimpleNamespace(ask_older=True))
    monkeypatch.setattr(
        box_snapshots.snap,
        "relation",
        lambda *a, **k: (_ for _ in ()).throw(OSError("not mounted")),
    )
    monkeypatch.setattr(worker, "run", lambda work, done, failed=None: done(work()))
    started = []
    fake = types.SimpleNamespace(toasts=[], _start_now=lambda box, then: started.append(box.name))
    fake._toast = fake.toasts.append
    fake._ask_before_start = lambda *a: pytest.fail("nothing to ask")
    monkeypatch.setattr(w, "snapshot_ui", object())
    w.Window._start(fake, a_box)
    assert started == [a_box.name]
    assert fake.toasts == [
        f"Snapshot folder not checked (not mounted); {a_box.name} starts as it is here"
    ]


def test_the_in_use_question_offers_to_clear_a_stale_mark(monkeypatch):
    import types

    from kiwi_custodia.ui.start_prompt import in_use_dialog

    check = types.SimpleNamespace(in_use_text=lambda: "lime for 60 days (since …)", can_clear=True)
    got = []
    dialog = in_use_dialog("work", check, got.append)
    assert "lime for 60 days" in dialog.get_body()
    assert dialog.get_response_label("clear") == "Not in use any more"
    dialog.emit("response", "clear")
    assert got == ["clear"]
    check.can_clear = False  # an older Kiwi Proxy cannot
    assert not in_use_dialog("work", check, got.append).has_response("clear")
