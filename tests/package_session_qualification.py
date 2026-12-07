#!/usr/bin/python3
"""Install both packages under a disposable dpkg root and exercise the shipped login helpers."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from package_login_probe import fresh_login

UNITS = {"gnome": "org.gnome.Shell@wayland.service", "kde": "plasma-kwin_wayland.service"}
EXT = "window-trial@native-desktop-control"


def output(*args, **opts):
    return subprocess.check_output([str(item) for item in args], text=True, **opts).strip()


def checked(*args, **opts):
    return subprocess.run([str(item) for item in args], check=True, **opts)


def setup_database(root, kde_archives):
    # State comes from the matching host packages or original distro archives.
    # This intentionally exercises the add-on's own dpkg lifecycle separately
    # from network dependency installation and display-manager session startup.
    database = root / "var/lib/dpkg"
    (database / "updates").mkdir(parents=True)
    records = []
    for name in ("gnome-shell", "libmutter-16-0", "kwin-wayland", "libkwin6",
                 "python3", "systemd", "python3-gi", "libkf6config-bin"):
        record = subprocess.run(["dpkg-query", "-s", name], text=True, capture_output=True)
        if record.returncode == 0 and "Status: install ok installed" in record.stdout:
            records.append(record.stdout.strip())
        else:
            if not kde_archives:
                raise RuntimeError(f"Supply --distro-debs with the matching {name} archive")
            match, = kde_archives.glob(f"{name}_*.deb")
            records.append(output("dpkg-deb", "-f", match) + "\nStatus: install ok installed")
    (database / "status").write_text("\n\n".join(records) + "\n")


def stage(args, lab):
    root = lab / "root"
    setup_database(root, args.distro_debs)
    dpkg_env = {**os.environ, "PATH": os.environ["PATH"] + ":/usr/sbin:/sbin"}
    packages = []
    for desktop in UNITS:
        package = args.packages / f"native-window-control-{desktop}_{args.version}_amd64.deb"
        if not package.is_file() or output("dpkg-deb", "-f", package, "Version") != args.version:
            raise RuntimeError(f"Missing package for the requested version at {package}")
        packages.append(package)
    checked("dpkg", f"--root={root}", f"--log={lab}/dpkg.log", "--force-not-root", "--install", *packages, env=dpkg_env)
    units = lab / "units"
    units.mkdir()
    for desktop, name in UNITS.items():
        path = Path("/usr/lib/systemd/user") / name
        if not path.exists():
            if not args.kde_unit:
                raise RuntimeError("Provide --kde-unit with the distribution KWin user unit")
            path = args.kde_unit
        shutil.copy2(path, units / name)
    (units / "qualification.target").write_text("[Unit]\nDescription=Private configuration qualification\nDefaultDependencies=no\n")
    for name in ("exit.target", "shutdown.target", "systemd-exit.service"):
        shutil.copy2(Path("/usr/lib/systemd/user") / name, units / name)
    for name in ("runtime", "config", "state", "data", "cache", "home"):
        (lab / name).mkdir(mode=0o700)
    env = {**os.environ, "HOME": str(lab / "home"), "XDG_RUNTIME_DIR": str(lab / "runtime"),
           "XDG_CONFIG_HOME": str(lab / "config"), "XDG_STATE_HOME": str(lab / "state"),
           "XDG_CACHE_HOME": str(lab / "cache"), "XDG_DATA_HOME": str(lab / "data"),
           "GSETTINGS_BACKEND": "keyfile", "SYSTEMD_UNIT_PATH": f"{lab}/config/systemd/user:{units}"}
    for key in ("DBUS_SESSION_BUS_ADDRESS", "DBUS_STARTER_ADDRESS", "DISPLAY", "WAYLAND_DISPLAY",
                "AT_SPI_BUS_ADDRESS", "SESSION_MANAGER", "DBUS_STARTER_BUS_TYPE"):
        env.pop(key, None)
    if args.kde_usr:
        env["WINDOW_QUAL_KDE_USR"] = str(args.kde_usr.resolve())
    checked("dbus-run-session", "--", sys.executable, __file__, "--session", lab, env=env, timeout=300)
    checked("dpkg", f"--root={root}", f"--log={lab}/dpkg.log", "--force-not-root", "--purge", *[f"native-window-control-{d}" for d in UNITS], env=dpkg_env)
    for d in UNITS:
        if (root / "usr/bin" / f"codex-window-session-{d}").exists():
            raise RuntimeError("Purge left a package executable in the test root")
    print("PASS: private dpkg install and purge completed with dependencies checked", flush=True)


def private_settings(desktop, value=None):
    if desktop == "gnome":
        from gi.repository import Gio
        settings = Gio.Settings.new("org.gnome.shell")
        if value is not None:
            for key, entries in value.items():
                settings.set_strv(key, entries)
            Gio.Settings.sync()
        return {key: list(settings.get_strv(key)) for key in ("enabled-extensions", "disabled-extensions")}
    suffix = ["--file", str(Path(os.environ["XDG_CONFIG_HOME"]) / "kwinrc"), "--group", "Plugins"]
    if value is not None:
        for key, item in value.items():
            checked("kwriteconfig6", *suffix, "--key", key, item)
    return {key: output("kreadconfig6", *suffix, "--key", key, "--default", "(absent)")
            for key in ("windowcontroltrialEnabled", "anotherPluginEnabled")}


def exercise(lab, desktop):
    name = UNITS[desktop]
    tool = lab / "root/usr/bin" / f"codex-window-session-{desktop}"
    drop = lab / "config/systemd/user" / f"{name}.d" / "80-native-window-control.conf"
    drop.parent.mkdir(parents=True)
    neighbor = drop.with_name("20-user-preference.conf")
    neighbor.write_text("[Service]\nEnvironment=QUALIFICATION_USER_SETTING=keep\n")
    before = private_settings(desktop, {"enabled-extensions": ["other@example.org"], "disabled-extensions": [EXT]}
                              if desktop == "gnome" else {"windowcontroltrialEnabled": "false", "anotherPluginEnabled": "true"})
    def manager_env():
        return output("systemctl", "--user", "show", name, "--property=Environment", "--value").split()

    checked("systemctl", "--user", "daemon-reload")
    original = manager_env()
    if "QUALIFICATION_USER_SETTING=keep" not in original or "NATIVE_WINDOW_CONTROL=1" in original:
        raise RuntimeError(f"Unexpected initial {name} environment")
    for _ in range(2):
        checked(tool, "enable")
        state = json.loads(output(tool, "status"))
        if not all(state[k] for k in ("managed", "override_matches_package", "picker_configured")):
            raise RuntimeError(f"Incomplete enable: {state}")
        env = manager_env()
        if ("NATIVE_WINDOW_CONTROL=1" not in env or "QUALIFICATION_USER_SETTING=keep" not in env or
                not any(e.startswith("LD_LIBRARY_PATH=") and f"native-window-control/{desktop}" in e for e in env)):
            raise RuntimeError(f"Manager did not load the package environment: {env}")
    fresh_login(lab, desktop, manager_env(), True)
    # A user may change independent settings while the opted-in session exists.
    if desktop == "gnome":
        current = private_settings(desktop)
        private_settings(desktop, {"enabled-extensions": [*current["enabled-extensions"], "new@example.org"]})
        before["enabled-extensions"].append("new@example.org")
    else:
        private_settings(desktop, {"anotherPluginEnabled": "false"})
        before["anotherPluginEnabled"] = "false"
    for _ in range(2):
        checked(tool, "rollback")
        if drop.exists() or not neighbor.exists() or manager_env() != original or private_settings(desktop) != before:
            raise RuntimeError("Rollback did not preserve unrelated configuration or restore initial routing settings")
    fresh_login(lab, desktop, manager_env(), False)
    # If this precise drop-in already belonged to the operator, never take ownership of it.
    sample = lab / "root/usr/share/doc" / f"native-window-control-{desktop}" / "window-control.conf"
    shutil.copy2(sample, drop)
    checked(tool, "enable")
    checked(tool, "rollback")
    if drop.read_bytes() != sample.read_bytes():
        raise RuntimeError("Rollback changed a pre-existing operator drop-in")
    drop.write_text("[Service]\nEnvironment=EXTERNAL_CONFIGURATION=1\n")
    result = subprocess.run([str(tool), "enable"], capture_output=True)
    if result.returncode == 0 or b"EXTERNAL_CONFIGURATION=1" not in drop.read_bytes():
        raise RuntimeError("The helper replaced a conflicting existing override")
    print(f"PASS: {desktop} package enable, live private-manager reload, idempotency and rollback", flush=True)


def session(lab):
    if Path(os.environ["XDG_RUNTIME_DIR"]) != lab / "runtime":
        raise RuntimeError("Use the private manager and runtime")
    manager = subprocess.Popen(["/usr/lib/systemd/systemd", "--user", "--unit=qualification.target"])
    try:
        deadline = time.monotonic() + 8
        while not (lab / "runtime/systemd/private").is_socket():
            if time.monotonic() > deadline or manager.poll() is not None:
                raise RuntimeError("Private systemd manager failed to start")
            time.sleep(.1)
        for desktop in UNITS:
            exercise(lab, desktop)
    finally:
        subprocess.run(["systemctl", "--user", "exit"], timeout=5, check=False, capture_output=True)
        try:
            manager.wait(timeout=5)
        except subprocess.TimeoutExpired:
            manager.kill()
            manager.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--packages", type=Path)
    parser.add_argument("--version", default="0.1~experimental2", help="Qualify this exact package version")
    parser.add_argument("--distro-debs", type=Path)
    parser.add_argument("--kde-unit", type=Path)
    parser.add_argument("--kde-usr", type=Path, help="Extracted Debian KDE /usr when Plasma is not installed")
    parser.add_argument("--session", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.session:
        session(args.session)
    else:
        if not args.packages:
            parser.error("--packages is required")
        with tempfile.TemporaryDirectory(prefix="window-package-") as temp:
            stage(args, Path(temp))
