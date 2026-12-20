"""containers/box/kc-init.sh: what did not install is tried again, not marked as done.

The part of the real script that installs and rebuilds, with its paths moved into a
temporary folder and a package manager that knows three packages."""

from __future__ import annotations

import io
import subprocess
import tarfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "containers" / "box" / "kc-init.sh"
KNOWN = "bash curl cowsay"


class Init:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.rebuild = root / "rebuild"
        self.state = root / "state"
        text = SCRIPT.read_text().split(
            "# ---------------------------------------------------------------- the user"
        )[0]
        # its own baseline and package manager, in place of the distribution's
        head, rest = text.split("pkg_install() {", 1)
        _body, rest = rest.split("\n}\n", 1)
        text = (
            head
            + "baseline() { echo $BASELINE; }\n"
            + 'pkg_install() {\n    for p in "$@"; do\n'
            + f'        echo "$p" >> {root}/asked\n'
            + '        case " $KNOWN " in *" $p "*) ;; *) return 1 ;; esac\n    done\n'
            + f'    for p in "$@"; do echo "$p" >> {root}/installed; done\n}}\n'
            + rest
        )
        text = text.replace("/var/lib/kiwi-custodia", str(self.state))
        text = text.replace("/run/kc-rebuild", str(self.rebuild))
        text = text.replace("/run/kc-setup.sh", str(root / "setup.sh"))
        text = text.replace("-C / ", f"-C {root}/fs ")
        (root / "fs").mkdir()
        self.script = root / "init.sh"
        self.script.write_text(text)

    def start(self, *, known=KNOWN, packages="", baseline="bash curl"):
        (self.root / "asked").write_text("")
        return subprocess.run(
            ["sh", str(self.script)], capture_output=True, text=True, timeout=30,
            env={
                "PATH": "/usr/bin:/bin", "KNOWN": known, "KC_PACKAGES": packages,
                "BASELINE": baseline, "KC_USER": "me", "KC_UID": "1000", "KC_GID": "1000",
                "KC_FAMILY": "zypper",
            },
        )  # fmt: skip

    def installed(self):
        f = self.root / "installed"
        return set(f.read_text().split()) if f.exists() else set()


@pytest.fixture
def init(tmp_path):
    return Init(tmp_path)


def test_a_first_start_installs_and_the_next_one_asks_for_nothing(init):
    out = init.start(packages="cowsay")
    assert out.returncode == 0 and "WARNING" not in out.stdout, out.stdout + out.stderr
    assert init.installed() == {"bash", "curl", "cowsay"}
    init.start(packages="cowsay")
    assert (init.root / "asked").read_text() == ""


def test_without_network_the_baseline_is_tried_again(init):
    out = init.start(known="", packages="cowsay", baseline="bash curl a b c d e")
    assert out.returncode == 0 and "the baseline did not install" in out.stdout
    assert not (init.state / "initialized").exists() and init.installed() == set()
    assert len((init.root / "asked").read_text().split()) < 12, "gives up after a few"
    out = init.start(packages="cowsay")
    assert init.installed() == {"bash", "curl", "cowsay"} and "WARNING" not in out.stdout


def test_one_unknown_package_takes_no_other_with_it_and_is_tried_again(init):
    out = init.start(packages="nope cowsay")
    assert "WARNING: could not install: nope (tried again at the next start)" in out.stdout
    assert init.installed() == {"bash", "curl", "cowsay"}
    out = init.start(packages="nope cowsay", known=KNOWN + " nope")
    assert "nope" in init.installed() and "WARNING" not in out.stdout
    assert (init.root / "asked").read_text().split() == ["nope"]


def test_a_baseline_package_this_image_lacks_is_said_once(init):
    out = init.start(baseline="bash curl mesa")
    assert "not in the baseline of this image: mesa" in out.stdout
    assert "WARNING" not in init.start(baseline="bash curl mesa").stdout


def _archive(init, data: bytes | None):
    init.rebuild.mkdir(exist_ok=True)
    (init.rebuild / "id").write_text("abc\n")
    if data is None:
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tf:
            info = tarfile.TarInfo("etc/mine")
            info.size = 1
            tf.addfile(info, io.BytesIO(b"x"))
        data = buf.getvalue()
    (init.rebuild / "files.tar").write_bytes(data)


def test_files_that_do_not_read_end_the_start_and_are_not_done(init):
    _archive(init, b"not an archive at all" * 100)
    out = init.start()
    assert out.returncode != 0 and "nothing was rebuilt" in out.stderr
    assert not (init.state / "rebuilt").exists()
    _archive(init, None)
    assert init.start().returncode == 0
    assert (init.root / "fs/etc/mine").exists() and (init.state / "rebuilt").read_text() == "abc\n"


def test_a_failed_setup_script_is_said_and_not_run_again(init):
    (init.root / "setup.sh").write_text(f"echo ran >> {init.root}/ran\nexit 3\n")
    assert "the setup script ended with an error" in init.start().stdout
    assert "setup script" not in init.start().stdout
    assert (init.root / "ran").read_text() == "ran\n"


def test_what_came_back_as_files_is_remembered_for_the_next_snapshot(init):
    _archive(init, None)
    (init.rebuild / "carried.txt").write_text("local sl\nfile /usr/bin/sl\n")
    (init.rebuild / "packages.txt").write_text("cowsay gone\n")
    assert init.start().returncode == 0
    record = init.root / "record.sh"
    record.write_text(
        SCRIPT.with_name("kc-record.sh")
        .read_text()
        .replace("/var/lib/kiwi-custodia", str(init.state))
    )

    def carried():
        out = subprocess.run(
            ["sh", str(record), "carried"], capture_output=True, text=True, check=True,
            env={"PATH": "/usr/bin:/bin", "KC_FAMILY": "dnf"},
        )  # fmt: skip
        return out.stdout.splitlines()

    assert carried() == ["local sl", "file /usr/bin/sl", "missing gone"]
    (init.state / "carried").unlink()
    (init.state / "rebuild-missing").unlink()
    assert carried() == [], "a box that was never rebuilt"
