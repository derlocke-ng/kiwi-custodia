#!/bin/sh
# kc-init — a kiwi-custodia box's first process. POSIX sh: it runs on busybox
# (Alpine) as well as on bash distros.
#
# Runs as container-root under podman's --init, in a stock distro image that
# kiwi-custodia bind-mounted this script into. On the first start it installs
# the baseline a desktop app needs (sudo, a locale, Mesa, a font, xdg-utils, and
# whatever the box asked for), then — every start — makes sure the host user
# exists with the same uid, has passwordless sudo and a runtime dir, and that
# every shell inherits the box's proxy environment. Then it holds the container
# open for `podman exec`.
#
# The box has no network but the exit: the tunnel sidecar in the same namespace
# makes the default route the exit, so package managers need no proxy setting.
# ALL_PROXY is set regardless, so tools that can speak SOCKS by name do (a
# .onion resolves only that way on a Tor exit).
#
#   KC_USER KC_UID KC_GID   the host user, mirrored (--userns keep-id)
#   KC_HOME                 the user's home in the box (a host directory)
#   KC_FAMILY               dnf | apt | pacman | zypper | apk
#   KC_PACKAGES             extra packages, space-separated
#   KC_SOCKS                the gateway forwarder (127.0.0.1:1080)
#   KC_BOX KC_EXIT_NAME     for the log line and the environment
set -eu

log() { printf 'kc-init: %s\n' "$*"; }
die() { printf 'kc-init: FATAL: %s\n' "$*" >&2; exit 1; }

# `kc-init baseline` (with KC_FAMILY) prints the baseline packages and stops.
MODE="${1:-}"

KC_FAMILY="${KC_FAMILY:-auto}"
if [ "$MODE" != baseline ]; then
    : "${KC_USER:?KC_USER is required}"
    : "${KC_UID:?KC_UID is required}"
    : "${KC_GID:?KC_GID is required}"
fi
KC_HOME="${KC_HOME:-/home/${KC_USER:-user}}"
KC_SHELL="${KC_SHELL:-}"
# "auto": any image — find its package manager.
if [ "$KC_FAMILY" = auto ]; then
    for cand in dnf apt-get pacman zypper apk; do
        if command -v "$cand" >/dev/null 2>&1; then KC_FAMILY="$cand"; break; fi
    done
    [ "$KC_FAMILY" = apt-get ] && KC_FAMILY=apt
    [ "$KC_FAMILY" = auto ] && die "no package manager found in this image (dnf, apt, pacman, zypper or apk)"
    log "package manager: $KC_FAMILY"
fi
KC_SOCKS="${KC_SOCKS:-127.0.0.1:1080}"
KC_BOX="${KC_BOX:-box}"
STAMP=/var/lib/kiwi-custodia/initialized
export DEBIAN_FRONTEND=noninteractive

# ----------------------------------------------------------------- packages
baseline() {
    case "$KC_FAMILY" in
      dnf)    echo "tar sudo shadow-utils passwd ca-certificates curl less bash bash-completion procps-ng gawk
                    glibc-langpack-en mesa-dri-drivers mesa-vulkan-drivers libglvnd-egl libglvnd-gles
                    dejavu-sans-fonts xdg-utils" ;;
      apt)    echo "tar sudo passwd ca-certificates curl less bash bash-completion procps locales gawk
                    libgl1 libegl1 libgles2 mesa-vulkan-drivers fonts-dejavu-core xdg-utils" ;;
      pacman) echo "tar sudo shadow ca-certificates curl less bash bash-completion procps-ng gawk
                    mesa vulkan-icd-loader ttf-dejavu xdg-utils" ;;
      zypper) echo "tar sudo shadow ca-certificates curl less bash bash-completion procps gawk
                    Mesa-dri libvulkan1 dejavu-fonts xdg-utils" ;;
      apk)    echo "tar sudo shadow bash ca-certificates curl less bash-completion procps gawk
                    mesa-dri-gallium mesa-egl mesa-gles font-dejavu xdg-utils" ;;
      *) die "unknown package family $KC_FAMILY" ;;
    esac
}

if [ "$MODE" = baseline ]; then
    baseline | tr -s ' \n' '\n\n' | grep -v '^$'
    exit 0
fi

pkg_install() {
    # shellcheck disable=SC2086
    case "$KC_FAMILY" in
      dnf)    dnf -y -q install --setopt=install_weak_deps=False "$@" ;;
      apt)    apt-get -qq update && apt-get -qq -y install --no-install-recommends "$@" ;;
      pacman) pacman -Syu --noconfirm --needed --quiet "$@" ;;
      zypper) zypper -q --non-interactive install --no-recommends "$@" ;;
      apk)    apk add -q "$@" ;;
    esac
}

# Installs what it is given, all at once; when that fails, one by one, so a package
# that does not exist takes no other with it. What did not install is in $failed.
# Three in a row that fail end it: the exit is not carrying traffic, and each try
# would wait for its timeouts.
install_each() {
    failed=""
    [ "$#" -gt 0 ] || return 0
    if pkg_install "$@" >/dev/null 2>&1; then return 0; fi
    in_a_row=0
    for pkg in "$@"; do
        if [ "$in_a_row" -lt 3 ] && pkg_install "$pkg" >/dev/null 2>&1; then
            in_a_row=0
        else
            failed="$failed $pkg"
            in_a_row=$((in_a_row + 1))
        fi
    done
}

# The extra packages of the box that are not in it yet. Only what did install is
# written down, so the next start tries the others again.
DONE_PKGS=/var/lib/kiwi-custodia/packages
install_wanted() {
    missing=""
    for pkg in ${KC_PACKAGES:-}; do
        grep -qxF "$pkg" "$DONE_PKGS" 2>/dev/null || missing="$missing $pkg"
    done
    [ -n "$missing" ] || return 0
    log "installing the box's packages:$missing"
    # shellcheck disable=SC2086
    install_each $missing
    mkdir -p "$(dirname "$DONE_PKGS")"
    for pkg in $missing; do
        case " $failed " in *" $pkg "*) ;; *) printf '%s\n' "$pkg" >> "$DONE_PKGS" ;; esac
    done
    [ -z "$failed" ] || log "WARNING: could not install:$failed (tried again at the next start)"
}

if [ ! -e "$STAMP" ]; then
    log "first start: installing the $KC_FAMILY baseline"
    # shellcheck disable=SC2046
    set -- $(baseline)
    install_each "$@"
    # shellcheck disable=SC2086
    if [ "$(set -- $failed; echo $#)" -eq "$#" ]; then
        # None of it: not a package missing in this distribution, but no network.
        log "WARNING: the baseline did not install, no package came through the exit; tried again at the next start"
    else
        [ -z "$failed" ] && log "packages installed" \
            || log "WARNING: not in the baseline of this image:$failed; the box works, apps may want them"
        mkdir -p "$(dirname "$STAMP")"
        date -u +%Y-%m-%dT%H:%M:%SZ > "$STAMP"
    fi
    set --
fi
install_wanted

# ------------------------------------------------------------------ rebuild
# A box restored from a snapshot on another device starts from its base image;
# kiwi-custodia mounts what the snapshot recorded at /run/kc-rebuild: the
# repositories and keys you added, the packages you installed, the system files
# you added or changed. Applied once, in that order.
REBUILD=/run/kc-rebuild
REBUILT=/var/lib/kiwi-custodia/rebuilt
# packages a rebuild could not install (a mirror down, the exit slow): tried
# again at every start until they install; the box's image keeps the list
MISSING=/var/lib/kiwi-custodia/rebuild-missing
# what came back as files of a package installed from a file: no package database
# knows it here, so the next snapshot reads it from this list (kc-record carried)
CARRIED=/var/lib/kiwi-custodia/carried
REBUILT_NOW=0

install_list() {
    install_each "$@"
    if [ -n "$failed" ]; then
        log "WARNING: could not install:$failed (tried again at the next start)"
        mkdir -p "$(dirname "$MISSING")"
        # shellcheck disable=SC2086
        printf '%s\n' $failed >> "$MISSING"
    fi
}

rebuild() {
    [ -f "$REBUILD/id" ] || return 0
    id="$(cat "$REBUILD/id")"
    [ "$(cat "$REBUILT" 2>/dev/null)" = "$id" ] && return 0
    log "rebuilding from a snapshot: repositories, packages, files"
    if [ -f "$REBUILD/files.tar" ] && ! tar -tf "$REBUILD/files.tar" >/dev/null 2>&1; then
        # Not "rebuilt": a box without its files would be kept as the box from now on.
        die "the files in the snapshot do not read; nothing was rebuilt. Restore another snapshot of this box"
    fi
    rm -f "$MISSING"
    if [ -s "$REBUILD/repo-files.txt" ] && [ -f "$REBUILD/files.tar" ]; then
        tar -xpf "$REBUILD/files.tar" -C / -T "$REBUILD/repo-files.txt" 2>/dev/null \
            || log "WARNING: some repository files did not unpack"
        [ "$KC_FAMILY" = apt ] && apt-get -qq update >/dev/null 2>&1
    fi
    if [ -s "$REBUILD/packages.txt" ]; then
        # shellcheck disable=SC2046
        set -- $(cat "$REBUILD/packages.txt")
        log "installing $# packages that were added to the box"
        install_list "$@"
    fi
    if [ -s "$REBUILD/requires.txt" ] && [ "$KC_FAMILY" = dnf ]; then
        # what packages installed from files need; they come back as files
        # shellcheck disable=SC2046
        dnf -y -q install --skip-unavailable --setopt=install_weak_deps=False $(cat "$REBUILD/requires.txt") \
            >/dev/null 2>&1 || log "WARNING: some requirements of packages installed from files are missing"
    fi
    if [ -f "$REBUILD/files.tar" ]; then
        tar -xpf "$REBUILD/files.tar" -C / 2>/dev/null || log "WARNING: some files did not unpack"
        log "system files put back: $(tar -tf "$REBUILD/files.tar" 2>/dev/null | wc -l)"
    fi
    mkdir -p "$(dirname "$REBUILT")"
    rm -f "$CARRIED"
    if [ -f "$REBUILD/carried.txt" ]; then cp "$REBUILD/carried.txt" "$CARRIED"; fi
    printf '%s\n' "$id" > "$REBUILT"
    REBUILT_NOW=1
    log "rebuilt"
}
rebuild

retry_missing() {
    [ "$REBUILT_NOW" = 0 ] && [ -s "$MISSING" ] || return 0
    # shellcheck disable=SC2046
    set -- $(sort -u "$MISSING")
    rm -f "$MISSING"
    log "installing what the rebuild could not: $*"
    install_list "$@"
    [ -s "$MISSING" ] || log "installed what the rebuild could not"
}
retry_missing

# ------------------------------------------------------------- setup script
# The box's own script (its editor's "Extra setup script"): once per build, as
# root, after the packages — on the box's first start here, and when it is
# rebuilt from a snapshot on another device. kiwi-custodia mounts it only when
# the box starts from its base image.
SETUP=/run/kc-setup.sh
SETUP_DONE=/var/lib/kiwi-custodia/setup-done
if [ -s "$SETUP" ] && [ ! -e "$SETUP_DONE" ]; then
    log "running the box's setup script"
    # Not run again by itself when it fails: part of it may have worked.
    sh "$SETUP" || log "WARNING: the setup script ended with an error"
    mkdir -p "$(dirname "$SETUP_DONE")"
    date -u +%Y-%m-%dT%H:%M:%SZ > "$SETUP_DONE"
fi

# A box made before the baseline grew: the few tools launcher scripts assume.
command -v awk >/dev/null 2>&1 || pkg_install gawk >/dev/null 2>&1 || log "WARNING: could not install gawk"

# ---------------------------------------------------------------- the user
if ! getent group "$KC_GID" >/dev/null 2>&1; then
    groupadd -g "$KC_GID" "$KC_USER" 2>/dev/null || addgroup -g "$KC_GID" "$KC_USER"
fi
group_name="$(getent group "$KC_GID" | cut -d: -f1)"
shell=""
if [ -n "$KC_SHELL" ]; then
    if [ -x "$KC_SHELL" ]; then shell="$KC_SHELL"; else log "WARNING: shell $KC_SHELL is not in this box; using bash"; fi
fi
[ -n "$shell" ] || { shell=/bin/bash; [ -x "$shell" ] || shell=/bin/sh; }
if ! getent passwd "$KC_UID" >/dev/null 2>&1; then
    useradd -M -u "$KC_UID" -g "$KC_GID" -d "$KC_HOME" -s "$shell" "$KC_USER" 2>/dev/null \
        || adduser -D -H -u "$KC_UID" -G "$group_name" -h "$KC_HOME" -s "$shell" "$KC_USER"
fi
user_name="$(getent passwd "$KC_UID" | cut -d: -f1)"
# the shell may have changed (set --shell), or bash arrived with the baseline
[ "$(getent passwd "$KC_UID" | cut -d: -f7)" = "$shell" ] \
    || usermod -s "$shell" "$user_name" 2>/dev/null || chsh -s "$shell" "$user_name" 2>/dev/null || true

# The home is the host's directory for this box; empty on the first start.
mkdir -p "$KC_HOME"
if [ -d /etc/skel ] && [ -z "$(ls -A "$KC_HOME" 2>/dev/null)" ]; then
    cp -r /etc/skel/. "$KC_HOME"/ 2>/dev/null || true
    chown -R "$KC_UID:$KC_GID" "$KC_HOME" 2>/dev/null || true
fi

for g in video render audio input; do
    getent group "$g" >/dev/null 2>&1 && usermod -aG "$g" "$user_name" 2>/dev/null || true
done

if command -v sudo >/dev/null 2>&1; then
    mkdir -p /etc/sudoers.d
    printf '%s ALL=(ALL) NOPASSWD:ALL\n' "$user_name" > /etc/sudoers.d/kiwi-custodia
    chmod 440 /etc/sudoers.d/kiwi-custodia
    # Fedora's sudo ships without includedir on some images; make sure it reads it.
    grep -qs 'sudoers.d' /etc/sudoers || echo '@includedir /etc/sudoers.d' >> /etc/sudoers
fi

# Where the desktop's sockets were mounted; the user owns it, like on the host.
mkdir -p "/run/user/$KC_UID"
chown "$KC_UID:$KC_GID" "/run/user/$KC_UID"
chmod 700 "/run/user/$KC_UID"

# ------------------------------------------------------------- environment
# The default route already is the exit, so no app needs a proxy setting. The
# gateway's SOCKS5 is named in KIWI_CUSTODIA_SOCKS for a tool you want to point
# at it by hand. ALL_PROXY is exported only on a remote-DNS exit (Tor), where a
# .onion resolves only that way — elsewhere it is left unset: Electron apps and
# other Chromium-based ones read all_proxy from the environment and choke on the
# socks5h form (empty responses, "no internet"), and double-proxying buys nothing.
proxy_lines=""
if [ "${KC_PROXY_ENV:-0}" = 1 ]; then
    proxy_lines="export ALL_PROXY=\"socks5h://$KC_SOCKS\" all_proxy=\"socks5h://$KC_SOCKS\"
export NO_PROXY=\"localhost,127.0.0.0/8\" no_proxy=\"localhost,127.0.0.0/8\""
fi
cat > /etc/profile.d/kiwi-custodia.sh <<EOF
# kiwi-custodia: this box is "$KC_BOX"; its only route is the exit "${KC_EXIT_NAME:-}".
# The default route already is the exit; nothing needs a proxy setting. The
# gateway's SOCKS5, for a tool you want to point at it: \$KIWI_CUSTODIA_SOCKS.
export KIWI_CUSTODIA_SOCKS="socks5h://$KC_SOCKS"
$proxy_lines
export LANG="\${LANG:-C.UTF-8}"
export KIWI_CUSTODIA_BOX="$KC_BOX"
EOF
chmod 644 /etc/profile.d/kiwi-custodia.sh
printf '%s\n' "$KC_BOX" > /etc/kiwi-custodia-box

# `kc-shell` is what `kiwi-custodia enter` and `run` exec: the user's login
# shell, so profile.d and the user's own rc files apply.
cat > /usr/local/bin/kc-shell <<'EOF'
#!/bin/sh
# the calling user's login shell; `kc-shell -c CMD` runs one command in it
sh="$(getent passwd "$(id -u)" | cut -d: -f7)"
[ -n "$sh" ] && [ -x "$sh" ] || sh=/bin/sh
exec "$sh" -l "$@"
EOF
chmod 755 /usr/local/bin/kc-shell

log "ready — $user_name in $KC_HOME, exit ${KC_EXIT_NAME:-?}"

# Hold the container open. podman's --init (catatonit) is PID 1 and reaps.
while true; do
    sleep 3600
done
