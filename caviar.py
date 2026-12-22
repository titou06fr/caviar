"""Caviar - lecteur PDF léger pour caviarder (biffer) des informations.

Le caviardage est réel : le texte, les images et les tracés sous les zones
noires sont supprimés du fichier (pas un simple rectangle posé par-dessus).

Interface : ui.html (affichée par pywebview / Edge WebView2).
Ce fichier contient la partie PDF : ouverture, rendu, recherche, enregistrement,
traitement par lot, préférences.

Les zones échangées avec l'interface sont en points PDF « affichés »
(page tournée, zoom 1) ; elles sont converties en coordonnées non tournées
avant le caviardage.
"""
import base64
import ctypes
import json
import os
import secrets
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from datetime import date

import pymupdf
import webview
from webview.dom import DOMEventHandler

import auto

# dossier des fichiers de l'interface (dans l'exécutable : dossier d'extraction PyInstaller)
HERE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
PREFS_PATH = os.path.join(os.environ.get("APPDATA", HERE), "Caviar", "preferences.json")
DEFAULT_OPTIONS = {"anonymous_name": True, "pseudo": False, "open_after": False, "output_dir": ""}
CODE_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # sans 0/O ni 1/I, faciles à confondre
RASTER_DPI = 200
BATCH_SUBDIR = "Caviardés"
VERSION = "2.0"
AUTHOR = "Thierry « T-tøø »"
MIN_W, MIN_H = 820, 560

# ---------- Win32 : fenêtre sans cadre (déplacement, redimensionnement…) ----------
user32 = ctypes.windll.user32
dwmapi = ctypes.windll.dwmapi


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.MonitorFromWindow.restype = wintypes.HMONITOR
user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
user32.GetDpiForWindow.argtypes = [wintypes.HWND]
user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                              ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.LoadImageW.restype = wintypes.HANDLE
user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
dwmapi.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]

SWP_MOVE = 0x0001 | 0x0004 | 0x0010            # NOSIZE | NOZORDER | NOACTIVATE
SWP_PLACE = 0x0004 | 0x0010                     # NOZORDER | NOACTIVATE
DWMWA_CORNER, DWMWA_BORDER_COLOR = 33, 34
CORNER_DEFAULT, CORNER_NONE, CORNER_ROUND = 0, 1, 2


def mouse_down():
    return user32.GetAsyncKeyState(0x01) & 0x8000


def cursor():
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def window_rect(hwnd):
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def work_area(hwnd):
    info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    user32.GetMonitorInfoW(user32.MonitorFromWindow(hwnd, 2), ctypes.byref(info))
    w = info.rcWork
    return w.left, w.top, w.right, w.bottom


def dwm_set(hwnd, attr, value):
    v = ctypes.c_uint(value)
    dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))


def expand_pdfs(paths):
    """Fichiers PDF désignés : les dossiers sont remplacés par les PDF qu'ils contiennent."""
    found = []
    for p in paths:
        if os.path.isdir(p):
            found += sorted(os.path.join(p, f) for f in os.listdir(p) if f.lower().endswith(".pdf"))
        elif p.lower().endswith(".pdf"):
            found.append(p)
    return found


def to_pdf_zones(doc, zones):
    """{page: [[x0, y0, x1, y1, étiquette]]} affichés -> {page: [(Rect non tourné, étiquette)]}."""
    out = {}
    for key, items in zones.items():
        page = doc[int(key)]
        out[int(key)] = [((pymupdf.Rect(z[:4]) * page.derotation_matrix).normalize(),
                          z[4] if len(z) > 4 else auto.MANUAL_TAG) for z in items]
    return out


def write_redacted(src_doc, out, zones, raster, pseudo):
    """Écrit la copie caviardée et renvoie les fuites détectées.

    zones : {page: [(Rect non tourné, étiquette)]}. En mode pseudo, la zone est
    remplie de gris clair et l'étiquette (« [NOM] », « [85 ans] »…) y est écrite.
    """
    # copie de travail : le document affiché reste intact
    doc = pymupdf.open(stream=src_doc.tobytes(), filetype="pdf")
    fill = (0.92, 0.93, 0.95) if pseudo else (0, 0, 0)
    for page_no, items in zones.items():
        if not items:
            continue
        page = doc[page_no]
        for r, _tag in items:
            page.add_redact_annot(r, fill=fill)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS)
    # supprime métadonnées, texte caché, pièces jointes, JavaScript, liens…
    doc.scrub()
    # vérification avant d'écrire les étiquettes (sinon elles passeraient pour des fuites)
    leaks = [] if raster else verify(doc, zones)
    if pseudo:
        for page_no, items in zones.items():
            written = []
            # une zone en grande partie couverte par une autre (plus grande) ne reçoit pas d'étiquette
            for r, tag in sorted(items, key=lambda it: -it[0].get_area()):
                if any((r & w).get_area() > 0.6 * r.get_area() for w in written):
                    continue
                write_tag(doc[page_no], r, tag)
                written.append(r)
    if raster:
        flat = pymupdf.open()
        for page in doc:
            pix = page.get_pixmap(dpi=RASTER_DPI)
            new = flat.new_page(width=page.rect.width, height=page.rect.height)
            new.insert_image(new.rect, pixmap=pix)
        doc = flat
    doc.save(out, garbage=4, deflate=True, clean=True)
    doc.close()
    return leaks


def write_tag(page, r, tag):
    """Écrit l'étiquette centrée dans la zone, dans le sens du texte qu'elle remplace.

    Zone plus large que haute à l'écran : texte à l'endroit pour le lecteur.
    Sinon, si elle est large dans le repère de la page, le texte d'origine y était
    écrit horizontalement (page tournée) : on écrit dans ce repère-là.
    """
    shown = r * page.rotation_matrix          # zone telle qu'affichée
    if abs(shown.width) >= abs(shown.height):
        box, rotate, back = shown, page.rotation, page.derotation_matrix
    elif r.width >= r.height:
        box, rotate, back = r, 0, pymupdf.Identity
    else:
        return
    width, height = abs(box.width), abs(box.height)
    size = min(height * 0.62, 10.0)
    text_w = pymupdf.get_text_length(tag, "helv", size)
    if text_w > width - 2:
        size *= (width - 2) / text_w
        text_w = pymupdf.get_text_length(tag, "helv", size)
    if size < 3:
        return
    # point de départ calculé dans le repère choisi, puis ramené dans celui de la page
    start = pymupdf.Point(box.x0 + (width - text_w) / 2, box.y0 + height / 2 + size * 0.35)
    page.insert_text(start * back, tag, fontsize=size, fontname="helv",
                     color=(0.27, 0.29, 0.38), rotate=rotate)


def verify(doc, zones):
    leaks = []
    for page_no, items in zones.items():
        if not items:
            continue
        chars = [ch for block in doc[page_no].get_text("rawdict")["blocks"]
                 for line in block.get("lines", []) for span in line["spans"]
                 for ch in span["chars"] if ch["c"].strip()]
        for r, _tag in items:
            # caractère resté sous la zone = boîte entièrement dans le rectangle
            # (le texte voisin peut être légèrement décalé après caviardage)
            zone = r + (-1, -1, 1, 1)
            txt = "".join(ch["c"] for ch in chars if pymupdf.Rect(ch["bbox"]) in zone)
            if txt:
                leaks.append(f"page {page_no + 1} : « {txt[:40]} »")
    return leaks


def output_name(src_path, folder, anonymous):
    """Nom de la copie caviardée.

    Par défaut un nom aléatoire sans lien avec l'original (dont le nom
    contient souvent celui du patient), sinon « <original>_caviarde.pdf ».
    """
    if not anonymous:
        return os.path.splitext(os.path.basename(src_path))[0] + "_caviarde.pdf"
    while True:
        code = "".join(secrets.choice(CODE_CHARS) for _ in range(6))
        name = f"caviarde_{date.today():%Y%m%d}_{code}.pdf"
        if not os.path.exists(os.path.join(folder, name)):
            return name


class Api:
    def __init__(self):
        self._doc = None
        self._path = None
        self._pending = None
        self._window = None
        self._lock = threading.Lock()
        self._restore_rect = None   # position avant agrandissement

    # ---------- fenêtre ----------
    def _hwnd(self):
        return int(self._window.native.Handle.ToInt64())

    def _place(self, l, t, r, b):
        user32.SetWindowPos(self._hwnd(), None, l, t, r - l, b - t, SWP_PLACE)

    def win_minimize(self):
        user32.ShowWindow(self._hwnd(), 6)

    def win_close(self):
        self._window.destroy()

    def win_toggle_max(self):
        hwnd = self._hwnd()
        if self._restore_rect:
            self._place(*self._restore_rect)
            self._restore_rect = None
            dwm_set(hwnd, DWMWA_CORNER, CORNER_ROUND)
        else:
            self._restore_rect = window_rect(hwnd)
            dwm_set(hwnd, DWMWA_CORNER, CORNER_NONE)
            self._place(*work_area(hwnd))
        return bool(self._restore_rect)

    def win_drag(self):
        """Suit la souris tant que le bouton est enfoncé ; bord haut de l'écran = agrandir."""
        hwnd = self._hwnd()
        x0, y0 = cursor()
        l, t, r, b = window_rect(hwnd)
        if self._restore_rect:
            rl, rt, rr, rb = self._restore_rect
            w, h = rr - rl, rb - rt
            l = int(x0 - (x0 - l) / (r - l) * w)
            self._restore_rect = None
            dwm_set(hwnd, DWMWA_CORNER, CORNER_ROUND)
            self._place(l, t, l + w, t + h)
            self._window.evaluate_js("setMaximized(false)")
        dx, dy = x0 - l, y0 - t
        moved = False
        while mouse_down():
            x, y = cursor()
            if (x, y) != (x0, y0):
                moved = True
                user32.SetWindowPos(hwnd, None, x - dx, y - dy, 0, 0, SWP_MOVE)
            time.sleep(0.008)
        if moved and cursor()[1] <= work_area(hwnd)[1] + 1:
            self.win_toggle_max()
        return bool(self._restore_rect)

    def win_resize(self, edge):
        """edge : combinaison de n, s, e, w (ex. « se » = coin bas-droit)."""
        hwnd = self._hwnd()
        if self._restore_rect:
            return
        scale = user32.GetDpiForWindow(hwnd) / 96
        min_w, min_h = int(MIN_W * scale), int(MIN_H * scale)
        x0, y0 = cursor()
        l0, t0, r0, b0 = window_rect(hwnd)
        while mouse_down():
            x, y = cursor()
            l, t, r, b = l0, t0, r0, b0
            if "e" in edge:
                r = max(r0 + x - x0, l0 + min_w)
            if "w" in edge:
                l = min(l0 + x - x0, r0 - min_w)
            if "s" in edge:
                b = max(b0 + y - y0, t0 + min_h)
            if "n" in edge:
                t = min(t0 + y - y0, b0 - min_h)
            self._place(l, t, r, b)
            time.sleep(0.008)

    def style_window(self):
        """Coins arrondis Windows 11, liseré clair et icône de la barre des tâches."""
        hwnd = self._hwnd()
        dwm_set(hwnd, DWMWA_CORNER, CORNER_ROUND)
        dwm_set(hwnd, DWMWA_BORDER_COLOR, 0x00FFE6EC)  # BGR : lavande très claire
        ico = os.path.join(HERE, "caviar.ico")
        for kind, metric in ((1, 11), (0, 49)):  # ICON_BIG / SM_CXICON, ICON_SMALL / SM_CXSMICON
            size = user32.GetSystemMetrics(metric)
            h = user32.LoadImageW(None, ico, 1, size, size, 0x10)
            if h:
                user32.SendMessageW(hwnd, 0x80, kind, h)

    def about(self):
        return {"version": VERSION, "author": AUTHOR, "pymupdf": pymupdf.VersionBind,
                "webview": getattr(webview, "__version__", ""), "python": sys.version.split()[0],
                "prefs": PREFS_PATH}

    # ---------- ouverture ----------
    def initial(self):
        paths = expand_pdfs(sys.argv[1:])
        if len(paths) > 1:
            return {"batch": paths}
        return self.open_path(paths[0]) if paths else None

    def open_dialog(self):
        res = self._window.create_file_dialog(
            webview.FileDialog.OPEN, allow_multiple=True,
            file_types=("PDF (*.pdf)", "Tous les fichiers (*.*)"))
        if not res:
            return None
        return {"batch": list(res)} if len(res) > 1 else self.open_path(res[0])

    def open_folder_dialog(self):
        """Choisir un dossier entier de PDF à traiter par lot."""
        res = self._window.create_file_dialog(webview.FileDialog.FOLDER)
        if not res:
            return None
        paths = expand_pdfs([res[0] if isinstance(res, (list, tuple)) else res])
        return {"batch": paths} if paths else {"error": "Aucun PDF dans ce dossier."}

    def open_path(self, path):
        try:
            doc = pymupdf.open(path)
        except Exception as exc:
            return {"error": f"Impossible d'ouvrir le fichier : {exc}"}
        if doc.needs_pass:
            self._pending = (doc, path)
            return {"needs_pass": True}
        return self._set(doc, path)

    def unlock(self, password):
        if not self._pending:
            return {"error": "Aucun document en attente."}
        doc, path = self._pending
        if not doc.authenticate(password):
            return {"error": "Mot de passe incorrect.", "needs_pass": True}
        self._pending = None
        return self._set(doc, path)

    def _set(self, doc, path):
        with self._lock:
            if self._doc:
                self._doc.close()
            self._doc, self._path = doc, path
            pages = [{"w": p.rect.width, "h": p.rect.height} for p in doc]
        return {"name": os.path.basename(path), "path": path, "pages": pages}

    # ---------- affichage ----------
    def render(self, page_no, scale):
        with self._lock:
            if not self._doc or page_no >= self._doc.page_count:
                return None
            page = self._doc[page_no]
            pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), annots=False)
            data = base64.b64encode(pix.tobytes("png")).decode()
        return "data:image/png;base64," + data

    def search(self, term):
        found = {}
        with self._lock:
            for page in self._doc:
                rects = [list(r * page.rotation_matrix) for r in page.search_for(term)]
                if rects:
                    found[page.number] = rects
        return found

    def detect(self):
        prefs = self.get_prefs()
        with self._lock:
            return auto.build_groups(self._doc, prefs)

    # ---------- préférences ----------
    # {"kinds": {catégorie: bool}, "ignore": [{"kind", "value"}], "words": [mot],
    #  "templates": [{"name", "w", "h", "words": [hachés], "zones": [{"page", "r", "all"}]}],
    #  "options": {...}}
    # « ignore » ne contient que des valeurs que l'utilisateur a choisi de NE PAS caviarder.
    def get_prefs(self):
        try:
            with open(PREFS_PATH, encoding="utf-8") as f:
                prefs = json.load(f)
        except (OSError, ValueError):
            prefs = {}
        return {"kinds": prefs.get("kinds", {}), "ignore": prefs.get("ignore", []),
                "words": prefs.get("words", []), "templates": prefs.get("templates", []),
                "options": {**DEFAULT_OPTIONS, **prefs.get("options", {})}}

    def save_prefs(self, prefs):
        current = self.get_prefs()
        current.update({k: prefs[k] for k in current if k in prefs})
        current["options"] = {**DEFAULT_OPTIONS, **current["options"]}
        os.makedirs(os.path.dirname(PREFS_PATH), exist_ok=True)
        with open(PREFS_PATH, "w", encoding="utf-8") as f:
            json.dump(current, f, ensure_ascii=False, indent=2)
        return current

    def save_template(self, name, zones):
        with self._lock:
            tpl = auto.template_from(self._doc, name, zones)
        prefs = self.get_prefs()
        prefs["templates"] = [t for t in prefs["templates"] if t["name"] != name] + [tpl]
        return self.save_prefs(prefs)

    def choose_folder(self):
        res = self._window.create_file_dialog(webview.FileDialog.FOLDER)
        if not res:
            return None
        return res[0] if isinstance(res, (list, tuple)) else res

    def open_folder(self, path):
        """Ouvre l'Explorateur sur le fichier (sélectionné) ou le dossier."""
        if os.path.isfile(path):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        elif os.path.isdir(path):
            os.startfile(path)

    def _output_dir(self, src_path, batch=False):
        chosen = self.get_prefs()["options"]["output_dir"]
        if chosen and os.path.isdir(chosen):
            return chosen
        folder = os.path.dirname(src_path)
        return os.path.join(folder, BATCH_SUBDIR) if batch else folder

    def batch_dir(self, first_path):
        return self._output_dir(first_path, batch=True)

    # ---------- enregistrement ----------
    def save(self, zones, raster, pseudo):
        """Enregistrement d'un fichier, avec la fenêtre « Enregistrer sous »."""
        folder = self._output_dir(self._path)
        anonymous = self.get_prefs()["options"]["anonymous_name"]
        res = self._window.create_file_dialog(
            webview.FileDialog.SAVE, directory=folder,
            save_filename=output_name(self._path, folder, anonymous), file_types=("PDF (*.pdf)",))
        if not res:
            return {"cancelled": True}
        out = res if isinstance(res, str) else res[0]
        if not out.lower().endswith(".pdf"):
            out += ".pdf"
        return self._save_to_path(zones, raster, pseudo, out)

    def save_to(self, zones, raster, pseudo, folder):
        """Enregistrement sans fenêtre, dans `folder` (traitement par lot)."""
        os.makedirs(folder, exist_ok=True)
        anonymous = self.get_prefs()["options"]["anonymous_name"]
        out = os.path.join(folder, output_name(self._path, folder, anonymous))
        # pas d'Explorateur à chaque document du lot : le bilan final propose d'ouvrir le dossier
        return self._save_to_path(zones, raster, pseudo, out, open_after=False)

    def _save_to_path(self, zones, raster, pseudo, out, open_after=True):
        if os.path.abspath(out) == os.path.abspath(self._path):
            return {"error": "Choisissez un autre nom : l'original n'est pas écrasé."}
        with self._lock:
            try:
                leaks = write_redacted(self._doc, out, to_pdf_zones(self._doc, zones), raster, pseudo)
            except Exception as exc:
                return {"error": f"Échec de l'enregistrement : {exc}"}
        if open_after and self.get_prefs()["options"]["open_after"]:
            self.open_folder(out)
        return {"path": out, "name": os.path.basename(out), "leaks": leaks}

    def batch_auto(self, paths, raster, pseudo, folder):
        """Traite sans intervention : propositions activées (préférences comprises) -> copie caviardée."""
        os.makedirs(folder, exist_ok=True)
        prefs = self.get_prefs()
        results = []
        for i, path in enumerate(paths):
            self._window.evaluate_js(f"batchProgress({i}, {len(paths)})")
            result = {"path": path}
            try:
                doc = pymupdf.open(path)
                if doc.needs_pass:
                    raise ValueError("protégé par un mot de passe")
                found = auto.build_groups(doc, prefs)
                zones = {}
                for g in found["groups"]:
                    if g["on"]:
                        for h in g["hits"]:
                            zones.setdefault(h["page"], []).append(h["r"] + [g["tag"]])
                out = os.path.join(folder, output_name(path, folder, prefs["options"]["anonymous_name"]))
                leaks = write_redacted(doc, out, to_pdf_zones(doc, zones), raster, pseudo)
                result.update(out=out, name=os.path.basename(out), zones=sum(map(len, zones.values())),
                              leaks=leaks, has_text=found["has_text"])
                doc.close()
            except Exception as exc:
                result["error"] = str(exc)
            results.append(result)
        self._window.evaluate_js(f"batchProgress({len(paths)}, {len(paths)})")
        return results


def bind_drop(window):
    def on_drop(e):
        files = e.get("dataTransfer", {}).get("files", [])
        paths = [f.get("pywebviewFullPath") for f in files if f.get("pywebviewFullPath")]
        if paths:
            window.evaluate_js(f"onDropped({json.dumps(expand_pdfs(paths))})")

    window.dom.document.events.drop += DOMEventHandler(on_drop, True, True)


def main():
    # icône propre dans la barre des tâches (sinon regroupée avec Python)
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Caviar.PDF")
    api = Api()
    window = webview.create_window(
        "Caviar", url=os.path.join(HERE, "ui.html"), js_api=api,
        width=1200, height=860, min_size=(MIN_W, MIN_H), background_color="#e7e9ff",
        frameless=True, easy_drag=False, shadow=True)
    api._window = window
    window.events.shown += api.style_window
    window.events.loaded += lambda: bind_drop(window)
    webview.start()


if __name__ == "__main__":
    main()
