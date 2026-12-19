"""Readalong desktop window: the local server plus a native window that shows it."""
import ctypes
import json
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

ICON = Path(__file__).parent / "web" / "icon.ico"


def fail_at_start(details):
    """pythonw has no console, so a broken install would otherwise close without a word."""
    import os
    log_dir = Path(os.environ.get("APPDATA", Path.home())) / "Readalong"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        with open(log_dir / "log.txt", "a", encoding="utf-8") as fh:
            fh.write(details + "\n")
    except OSError:
        pass
    ctypes.windll.user32.MessageBoxW(
        None, f"Readalong could not start. Run install.bat -Repair.\n\nDetails are in {log_dir / 'log.txt'}",
        "Readalong", 0x10)


try:
    import server  # noqa: E402
except Exception:
    fail_at_start(traceback.format_exc())
    sys.exit(1)


def quiet_console():
    # pythonw has no console: libraries that print (download progress bars) would crash on None.
    if sys.stdout is None or sys.stderr is None:
        server.DATA.mkdir(parents=True, exist_ok=True)
        sink = open(server.LOG_FILE, "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or sink
        sys.stderr = sys.stderr or sink


def crash_logging():
    """Every failure ends up in log.txt: Python errors on any thread, and hard crashes (faulthandler)."""
    import faulthandler
    import threading
    server.DATA.mkdir(parents=True, exist_ok=True)
    global _fault_file  # must stay open for faulthandler
    _fault_file = open(server.DATA / "crash.txt", "a", encoding="utf-8")
    faulthandler.enable(_fault_file)
    sys.excepthook = lambda t, e, tb: server.log("crash: " + "".join(traceback.format_exception(t, e, tb)))
    threading.excepthook = lambda a: server.log(f"thread {a.thread.name}: " + "".join(
        traceback.format_exception(a.exc_type, a.exc_value, a.exc_traceback)))


def watch_webview(window):
    """If the page's renderer dies, log it and reload instead of leaving a blank window."""
    global _watching
    if globals().get("_watching"):
        return  # "loaded" fires again after every reload
    _watching = True
    try:
        from System import Action, EventHandler
        from Microsoft.Web.WebView2.Core import CoreWebView2ProcessFailedEventArgs
        form = window.native

        def hook():
            core = form.browser.webview.CoreWebView2

            def failed(_, args):
                server.log(f"webview process failed: {args.ProcessFailedKind}")
                try:
                    core.Reload()
                except Exception:
                    pass
            core.ProcessFailed += EventHandler[CoreWebView2ProcessFailedEventArgs](failed)
        form.Invoke(Action(hook))
    except Exception:
        server.log("webview watch: " + traceback.format_exc())


def single_instance():
    """True if no other Readalong is running. Two copies would overwrite each other's saved positions."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    global _mutex  # kept alive for the life of the process
    _mutex = k32.CreateMutexW(None, False, "Local\\ReadalongApp")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        show_open_window()
        return False
    return True


def show_open_window():
    """Bring the Readalong window that is already open to the front, quietly."""
    from ctypes import wintypes
    u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
    k32.OpenProcess.restype = wintypes.HANDLE
    found = []

    def check(hwnd, _):
        title = ctypes.create_unicode_buffer(64)
        u32.GetWindowTextW(hwnd, title, 64)
        if title.value != "Readalong" or not u32.IsWindowVisible(hwnd):
            return True
        pid, name, size = wintypes.DWORD(), ctypes.create_unicode_buffer(260), wintypes.DWORD(260)
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if h and k32.QueryFullProcessImageNameW(h, 0, name, ctypes.byref(size)) and name.value.lower().endswith(("python.exe", "pythonw.exe")):
            found.append(hwnd)  # ours, not an Explorer window on a folder called Readalong
        k32.CloseHandle(h)
        return not found

    u32.EnumWindows(ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(check), 0)
    if found:
        if u32.IsIconic(found[0]):
            u32.ShowWindow(found[0], 9)  # SW_RESTORE
        u32.SetForegroundWindow(found[0])


def set_icon(window):
    """Give the window and its taskbar button the Readalong icon instead of Python's."""
    try:
        import clr  # noqa: F401  (pythonnet, installed with pywebview)
        from System import Action
        from System.Drawing import Icon
        form = window.native
        if form.InvokeRequired:
            form.Invoke(Action(lambda: setattr(form, "Icon", Icon(str(ICON)))))
        else:  # before_show runs on the UI thread itself
            form.Icon = Icon(str(ICON))
    except Exception:
        server.log("icon: " + traceback.format_exc())


def bind(window):
    """Runs once the window exists: icon, plus drag-and-drop of book folders."""
    from webview.dom import DOMEventHandler

    def on_drop(event):
        added, errors = [], []
        try:
            for f in event.get("dataTransfer", {}).get("files", []):
                path = f.get("pywebviewFullPath")
                if not path:
                    continue
                book, err = server.add_book(path)
                if book:
                    added.append(book["id"])
                else:
                    errors.append(f"{Path(path).name}: {err}")
        except Exception:
            server.log("drop: " + traceback.format_exc())
            errors.append("Couldn't add that. Settings > Problems has the details.")
        finally:  # the page waits for this answer to finish the drop
            payload = json.dumps({"added": added, "errors": errors})
            window.evaluate_js(f"window.onNativeDrop && window.onNativeDrop({payload})")

    window.dom.document.events.dragover += DOMEventHandler(lambda e: None, True, True)
    window.dom.document.events.drop += DOMEventHandler(on_drop, True, True)


def wait_for_old_copy():
    """After an update the new copy starts while the old one closes: wait for it (up to 20 s)."""
    if "--wait-pid" not in sys.argv:
        return
    try:
        pid = int(sys.argv[sys.argv.index("--wait-pid") + 1])
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if h:
            k32.WaitForSingleObject(h, 20000)
            k32.CloseHandle(h)
    except (ValueError, IndexError, OSError):
        pass


def restart(window):
    """Start a fresh copy (it waits for this one), then close this window."""
    import os
    import subprocess
    exe = Path(sys.executable).with_name("pythonw.exe")
    subprocess.Popen([str(exe if exe.exists() else sys.executable), str(Path(__file__).resolve()), "--wait-pid", str(os.getpid())],
                     creationflags=0x00000008 | 0x00000200)  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    window.destroy()


def main():
    quiet_console()
    wait_for_old_copy()
    if not single_instance():
        return
    crash_logging()
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Readalong.App")
    import webview

    _, url = server.start()
    # the window's color before the page paints, matching the chosen theme so it never flashes
    bg = {"amoled": "#000000", "light": "#f6f4ef", "purple": "#1e1e1e"}.get(server.state["settings"].get("theme"), "#16140f")
    window = webview.create_window(
        "Readalong", url, width=1180, height=800, min_size=(720, 520), background_color=bg,
        text_select=True,  # pywebview blocks all selection by default; app.css allows it only in the reading text
    )
    server.window = window
    server.restart_hook = lambda: restart(window)
    import threading
    threading.Thread(target=server.auto_update_loop, daemon=True).start()  # daemon: closing must not wait for it
    # Set before the window first appears, so Python's icon never flashes on the taskbar.
    window.events.before_show += lambda: set_icon(window)
    window.events.loaded += lambda: watch_webview(window)
    webview.start(bind, window, private_mode=False, storage_path=str(server.DATA / "webview"))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        fail_at_start(traceback.format_exc())
        sys.exit(1)
