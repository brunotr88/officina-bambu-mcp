"""Where Bambu Studio lives on this machine: executable, profiles, user presets.

Everything can be overridden with environment variables:
  BAMBU_STUDIO_EXE        path to the Bambu Studio executable
  BAMBU_STUDIO_DATA       Bambu Studio data folder (the one with system/ and user/)
  BAMBU_STUDIO_RESOURCES  Bambu Studio resources folder (the one with profiles/), if not next to the program
"""
import glob
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
from functools import lru_cache

SYSTEM = platform.system()  # Darwin | Windows | Linux
# Linux inside Windows: Bambu Studio is the Windows program, so it gets Windows paths and its folders are under /mnt
WSL = SYSTEM == "Linux" and "microsoft" in platform.release().lower()


_found = {}                 # what Windows answered; failures are not kept, so they are tried again


def windows_app():
    """Bambu Studio is a Windows program called from WSL (it could also be the Linux one, inside WSL)."""
    return WSL and str(executable() or "").lower().endswith(".exe")


def _ask(cmd, timeout=20):
    """Text a helper program prints, "" when it fails. It never gets our stdin: that is the MCP channel."""
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout.decode("utf-8", "replace").strip() if r.returncode == 0 else ""


def _powershell(command):
    return _ask(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                 "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + command])


def _quoted(text):
    """A PowerShell string: it also takes the typographic apostrophes as quotes."""
    return "'" + re.sub("(['\u2018\u2019\u201a\u201b])", r"\1\1", text) + "'"


def _windows_env(name):
    """A Windows environment variable with a folder, as a WSL path. None when it is not needed or cannot be read."""
    if not windows_app():
        return None
    if name not in _found:
        out = _powershell(f"$env:{name}")
        path = _ask(["wslpath", "-u", out], 5) if out else ""
        if not path:
            return None
        _found[name] = path
    return _found[name]


def native_path(path):
    """The path as the Bambu Studio program wants it: a Windows path when it is called from WSL."""
    if not (str(path).startswith("/") and windows_app()):
        return path
    out = _ask(["wslpath", "-w", path], 5)
    if not out:
        raise OSError(f"Windows cannot use the path {path}")
    return out


def temp_dir():
    """A new folder for Bambu Studio's command line. From WSL on the Windows side, where the program can write."""
    base = _windows_env("TEMP")
    return tempfile.mkdtemp(prefix="ubmcp_", dir=base if base and os.path.isdir(base) else None)


def documents_dir():
    home = _windows_env("USERPROFILE") or os.path.expanduser("~")
    return os.path.join(home, "Documents")


def executable():
    env = os.environ.get("BAMBU_STUDIO_EXE")
    if env:
        return env
    cands = []
    if SYSTEM == "Darwin":
        cands = ["/Applications/BambuStudio.app/Contents/MacOS/BambuStudio",
                 os.path.expanduser("~/Applications/BambuStudio.app/Contents/MacOS/BambuStudio")]
    elif SYSTEM == "Windows":
        for root in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", "")):
            if root:
                cands.append(os.path.join(root, "Bambu Studio", "bambu-studio.exe"))
    else:
        cands = ["/mnt/c/Program Files/Bambu Studio/bambu-studio.exe"] if WSL else []
        cands += [shutil.which("bambu-studio") or "", *glob.glob(os.path.expanduser("~/Applications/Bambu*Studio*.AppImage")),
                 *glob.glob(os.path.expanduser("~/Downloads/Bambu*Studio*.AppImage"))]
    for c in cands:
        if c and os.path.exists(c):
            return c
    return None


def data_dir():
    env = os.environ.get("BAMBU_STUDIO_DATA")
    if env:
        return env
    if SYSTEM == "Darwin":
        return os.path.expanduser("~/Library/Application Support/BambuStudio")
    if SYSTEM == "Windows":
        return os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "BambuStudio")
    appdata = _windows_env("APPDATA")
    if appdata:
        return os.path.join(appdata, "BambuStudio")
    return os.path.expanduser("~/.config/BambuStudio")


def app_config():
    """Bambu Studio's own settings (BambuStudio.conf) as a dict, {} if missing or unreadable."""
    try:
        with open(os.path.join(data_dir(), "BambuStudio.conf"), encoding="utf-8") as f:
            txt = f.read()
        return json.JSONDecoder().raw_decode(txt[txt.find("{"):])[0]     # Windows adds a checksum line at the end
    except (OSError, ValueError):
        return {}


BED_TYPES = ["Cool Plate", "Engineering Plate", "High Temp Plate", "Textured PEI Plate", "Supertack Plate"]


def preferred_bed_type(machine):
    """The plate the user picked in Bambu Studio for this printer preset, else the last one used there."""
    conf = app_config()
    bed = (conf.get("user_bed_type_list") or {}).get(machine)
    if bed in BED_TYPES:
        return bed
    try:
        i = int(conf.get("app", {}).get("curr_bed_type", 0))      # Bambu's BedType: 1 = Cool Plate ...
    except (TypeError, ValueError):
        i = 0
    return BED_TYPES[i - 1] if 1 <= i <= len(BED_TYPES) else None


def resources_dir():
    """Bambu Studio's resources folder (with profiles/BBL): next to the program on Windows, in the app bundle on macOS,
    in an extracted AppImage or a system install on Linux. BAMBU_STUDIO_RESOURCES overrides it."""
    env = os.environ.get("BAMBU_STUDIO_RESOURCES")
    if env:
        return env
    exe = executable()
    if not exe:
        return None
    here = os.path.dirname(os.path.realpath(exe))
    if SYSTEM == "Darwin":
        return os.path.normpath(os.path.join(here, "..", "Resources"))
    for c in (os.path.join(here, "resources"), os.path.join(here, "..", "resources"),
              os.path.join(here, "..", "share", "BambuStudio", "resources"), "/usr/share/BambuStudio/resources",
              "/app/share/BambuStudio/resources"):
        if os.path.isdir(os.path.join(c, "profiles")):
            return os.path.normpath(c)
    return None


def profile_roots():
    """Folders with the BBL system profiles, newest first (the data folder gets updates before the app)."""
    roots = [os.path.join(data_dir(), "system", "BBL")]
    res = resources_dir()
    if res:
        roots.append(os.path.join(res, "profiles", "BBL"))
    return [_near_copy(r) for r in roots if os.path.isdir(r)]


def cache_dir():
    return os.environ.get("UBMCP_CACHE") or os.path.join(
        os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "officina-bambu-mcp")


def _near_copy(root):
    """From WSL, reading the 3000 profile files on the Windows disk takes about 20 s: they are copied once to the
    Linux disk (3 s), again when Bambu Studio updates them (its BBL.json changes)."""
    if not (root.startswith("/mnt/") and windows_app()):
        return root
    try:
        st = os.stat(root + ".json")
    except OSError:
        return root
    return _copy_profiles(root, f"{st.st_mtime_ns}-{st.st_size}")


@lru_cache(maxsize=4)
def _copy_profiles(root, stamp):
    name = hashlib.sha1(f"{root}|{stamp}".encode()).hexdigest()[:12]
    dest = os.path.join(cache_dir(), "profiles", name)
    if os.path.isdir(dest):
        return dest
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = tempfile.mkdtemp(prefix=name + ".", dir=os.path.dirname(dest))
    try:
        with subprocess.Popen(["tar", "c", "-C", root, "."], stdout=subprocess.PIPE, stdin=subprocess.DEVNULL) as src:
            done = subprocess.run(["tar", "x", "-C", tmp], stdin=src.stdout, timeout=120)
            src.stdout.close()
        if src.returncode or done.returncode:
            raise OSError("copy failed")
        os.rename(tmp, dest)
    except (OSError, subprocess.SubprocessError):
        shutil.rmtree(tmp, ignore_errors=True)
        return dest if os.path.isdir(dest) else root       # another server may have made it meanwhile
    return dest


def user_id():
    """The signed-in user's preset folder (Bambu Studio stores it as preset_folder in BambuStudio.conf)."""
    conf = os.path.join(data_dir(), "BambuStudio.conf")
    try:
        with open(conf, encoding="utf-8") as f:
            txt = f.read()
        # the file is JSON preceded by a comment line in some versions
        start = txt.find("{")
        data = json.JSONDecoder().raw_decode(txt[start:])[0] if start >= 0 else {}
        folder = data.get("app", {}).get("preset_folder") or data.get("preset_folder")
        if folder:
            return str(folder)
    except (OSError, ValueError):
        pass
    users = [d for d in glob.glob(os.path.join(data_dir(), "user", "*")) if os.path.isdir(d)]
    named = [os.path.basename(d) for d in users if os.path.basename(d) != "default"]
    return named[0] if named else ("default" if users else None)


def user_dir(kind=None):
    uid = user_id()
    if not uid:
        return None
    base = os.path.join(data_dir(), "user", uid)
    return os.path.join(base, kind) if kind else base


def version():
    exe = executable()
    if not exe:
        return None
    if SYSTEM == "Darwin":
        plist = os.path.normpath(os.path.join(os.path.dirname(exe), "..", "Info.plist"))
        if not os.path.isfile(plist):          # BAMBU_STUDIO_EXE set to a missing program
            return None
        try:
            out = subprocess.run(["/usr/libexec/PlistBuddy", "-c", "Print :CFBundleShortVersionString", plist],
                                 capture_output=True, text=True, timeout=10)
            return (out.stdout.strip() or None) if out.returncode == 0 else None
        except (OSError, subprocess.SubprocessError):
            return None
    if SYSTEM == "Windows" or windows_app():
        return _windows_version(exe)
    return None


def _windows_version(exe):
    if exe not in _found:
        out = _powershell(f"(Get-Item -LiteralPath {_quoted(native_path(exe))}).VersionInfo.FileVersion")
        if not out:
            return None
        _found[exe] = out
    return _found[exe]


_CLI_FLAGS = ("--slice", "--outputdir", "--export-3mf", "--export-slicedata")


def instances():
    """Running Bambu Studio processes: [(pid, True if it is a command-line run, e.g. a slicing)]."""
    try:
        if SYSTEM == "Windows" or windows_app():
            return [(0, False)] if "bambu-studio.exe" in _ask(["tasklist.exe"], 10).lower() else []
        out = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    found = []
    for line in out.splitlines():
        pid, _, cmd = line.strip().partition(" ")
        prog = cmd.split(" --", 1)[0]
        if prog.endswith(("Contents/MacOS/BambuStudio", "bambu-studio", "BambuStudio.AppImage")):
            found.append((int(pid), any(f in cmd for f in _CLI_FLAGS)))
    return found


def is_running():
    """Is the Bambu Studio app open (a window, not a command-line slicing)?"""
    return any(not cli for _, cli in instances())


def open_in_gui(path):
    """Open a project in the Bambu Studio window (starts it if needed)."""
    path = os.path.abspath(path)
    if SYSTEM == "Darwin":
        app = executable()
        if app and not is_running():
            # cold start: run the program with the file, as Bambu Studio does for a new window itself; handing
            # the file over with `open -a` while the app starts can leave it running without any window, and
            # while a command-line slicing runs macOS would hand it to that one
            subprocess.Popen([app, path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        else:
            bundle = app.split("/Contents/")[0] if app and "/Contents/" in app else "BambuStudio"
            subprocess.Popen(["open", "-a", bundle, path])
    elif SYSTEM == "Windows":
        subprocess.Popen([executable() or "bambu-studio.exe", path])
    else:
        subprocess.Popen([executable() or "bambu-studio", native_path(path)], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return path


def bambu_connect():
    """Path of the Bambu Connect app, if installed."""
    if SYSTEM == "Darwin":
        for c in ("/Applications/Bambu Connect.app", os.path.expanduser("~/Applications/Bambu Connect.app")):
            if os.path.exists(c):
                return c
    elif SYSTEM == "Windows":
        for root in (os.environ.get("LOCALAPPDATA", ""), os.environ.get("ProgramFiles", r"C:\Program Files")):
            hits = glob.glob(os.path.join(root, "*", "Bambu Connect*.exe"))
            hits += glob.glob(os.path.join(root, "Programs", "*", "Bambu Connect*.exe"))
            if hits:
                return hits[0]
    elif windows_app():                             # installed = its bambu-connect:// links are registered
        return "bambu-connect" if _ask(["reg.exe", "query", r"HKCR\bambu-connect\shell\open\command", "/ve"], 10) else None
    return None


def send_to_bambu_connect(path, name):
    """Hand a sliced .gcode.3mf to Bambu Connect (official URL scheme). The user picks the printer and presses Send."""
    from urllib.parse import quote
    url = f"bambu-connect://import-file?path={quote(native_path(os.path.abspath(path)), safe='')}&name={quote(name, safe='')}&version=1.0.0"
    if SYSTEM == "Darwin":
        subprocess.Popen(["open", url])
    elif SYSTEM == "Windows":
        os.startfile(url)  # noqa: S606
    elif windows_app():
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                        "Start-Process -ErrorAction Stop -FilePath '" + url.replace("'", "%27") + "'"],
                       check=True, timeout=30, stdin=subprocess.DEVNULL)
    else:
        subprocess.Popen(["xdg-open", url])
    return url
