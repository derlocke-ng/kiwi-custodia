"""Data model: what a box is. Nothing that runs, nothing secret."""

from __future__ import annotations

import datetime as dt
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

# These name folders, files and containers on this machine or go onto podman's command
# line, and can come from a snapshot somebody else wrote: never a path, never an option.
Ident = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,99}$")]
BoxName = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")]
Image = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._/:@+-]{0,254}$")]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Box(Strict):
    """One distribution with a home of its own, exiting through one kiwi-proxy
    exit. ``exit`` is the exit's id (kiwi-proxy's store has the rest); the box has
    no route but that exit, which is the whole point, so it is not optional.

    ``image`` is pinned at creation from the distro's default so a box keeps the
    base it was made from; ``packages`` is what the first-run init added on top
    of the distro's baseline, replayed if the container is ever rebuilt."""

    id: Ident
    name: BoxName
    created: dt.datetime
    distro: str  # key into distros.DISTROS
    image: Image
    exit: Ident  # kiwi-proxy exit id
    hostname: str | None = None  # the box's hostname; its name when None
    packages: list[str] = Field(default_factory=list)  # extra packages the init installs
    gpu: bool = True  # pass /dev/dri in, for hardware rendering
    # The desktop's display, sound, session bus and GPU in the box, so its apps
    # open on this desktop. False: terminal only, none of them (and no GPU).
    desktop_access: bool = True
    shell: str | None = None  # the user's login shell in the box; bash when None and present
    desktop_entry: bool = False  # a terminal entry for the box in the app grid
    # The colour of the box's Custodia icon: a kiwi-icons colourway (ocean, ...),
    # "" for Kiwi Custodia's own. A new box gets one no other box has.
    color: str = ""
    # Its icon: "" is the Custodia kiwi in its colour; "custom:<file>" one of your
    # own from the icons folder (kiwi_custodia.icons.custom_dir).
    icon: str = ""
    exported: list[str] = Field(default_factory=list)  # desktop file ids exported to the host
    # Runs once as root when the box is rebuilt on another device, after its
    # packages and files: for what a package list cannot say.
    setup_script: str = ""
    notes: str = ""

    @property
    def host(self) -> str:
        return self.hostname or self.name


class ExportedApp(Strict):
    """A desktop file read out of a box, enough to show it and export it."""

    id: str  # the desktop file's basename without .desktop
    name: str
    exec: str
    icon: str | None = None
    comment: str | None = None
    categories: list[str] = Field(default_factory=list)
    terminal: bool = False
    nodisplay: bool = False
    startup_wm_class: str | None = None


BoxState = Literal["running", "stopped", "gateway-down"]
