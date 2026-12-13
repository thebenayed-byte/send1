# -*- coding: utf-8 -*-
"""
LanTransfert (mobile) - interface Kivy.
Onglet Envoyer  : choisissez des fichiers -> ils sont aussitôt visibles sur l'autre appareil.
Onglet Recevoir : galerie de miniatures -> touchez un fichier pour le télécharger (bouton Annuler).
"""
import io
import os
import queue
import threading
import time

from kivy.app import App
from kivy.clock import Clock
from kivy.core.image import Image as CoreImage
from kivy.lang import Builder
from kivy.metrics import dp
from kivy.properties import BooleanProperty, StringProperty
from kivy.uix.behaviors import ButtonBehavior
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.filechooser import FileChooserListView
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.progressbar import ProgressBar
from kivy.uix.scrollview import ScrollView
from kivy.uix.tabbedpanel import TabbedPanel, TabbedPanelItem
from kivy.uix.textinput import TextInput
from kivy.utils import platform

import core

KV = """
<Tile>:
    orientation: 'vertical'
    size_hint_y: None
    height: self.width * 0.5625 + dp(66)
    padding: dp(3)
    spacing: dp(3)
    canvas.before:
        Color:
            rgba: (0.10, 0.45, 0.90, 1) if self.selected else (0.17, 0.17, 0.17, 1)
        Rectangle:
            pos: self.pos
            size: self.size
    FloatLayout:
        size_hint_y: None
        height: self.width * 0.5625
        canvas.before:
            Color:
                rgba: 0.24, 0.24, 0.24, 1
            Rectangle:
                pos: self.pos
                size: self.size
        Image:
            id: thumb
            opacity: 0
            fit_mode: 'cover'
            size_hint: 1, 1
            pos_hint: {'x': 0, 'y': 0}
        Label:
            text: root.ext_text
            bold: True
            font_size: '20sp'
            size_hint: 1, 1
            pos_hint: {'x': 0, 'y': 0}
        Label:
            text: root.duration
            opacity: 1 if root.duration else 0
            font_size: '11sp'
            bold: True
            size_hint: None, None
            size: self.texture_size[0] + dp(10), self.texture_size[1] + dp(4)
            pos_hint: {'right': 0.98, 'y': 0.04}
            canvas.before:
                Color:
                    rgba: 0, 0, 0, 0.85
                Rectangle:
                    pos: self.pos
                    size: self.size
    Label:
        text: root.name
        font_size: '12sp'
        bold: True
        halign: 'left'
        valign: 'top'
        size_hint_y: None
        height: dp(34)
        text_size: self.width, self.height
        max_lines: 2
    Label:
        text: root.size_text
        font_size: '11sp'
        color: 0.7, 0.7, 0.7, 1
        halign: 'left'
        valign: 'middle'
        size_hint_y: None
        height: dp(16)
        text_size: self.width, self.height
"""


class Tile(ButtonBehavior, BoxLayout):
    name = StringProperty("")
    size_text = StringProperty("")
    duration = StringProperty("")
    ext_text = StringProperty("")
    selected = BooleanProperty(False)

    def set_texture(self, tex):
        img = self.ids.thumb
        img.texture = tex
        img.opacity = 1
        self.ext_text = ""


class Gallery(BoxLayout):
    """Grille de miniatures façon YouTube (2 colonnes sur téléphone)."""

    def __init__(self, on_tap, empty_text, **kw):
        super().__init__(orientation="vertical", **kw)
        self.on_tap = on_tap
        self.items = []
        self.textures = {}     # key -> texture
        self.tiles = {}        # key -> Tile
        self.selected = set()
        self._sig = None

        self.empty = Label(text=empty_text, color=(0.6, 0.6, 0.6, 1),
                           size_hint_y=None, height=dp(90))
        self.empty.bind(size=lambda i, v: setattr(i, "text_size", (v[0] - dp(20), None)))
        self.add_widget(self.empty)

        self.scroll = ScrollView(do_scroll_x=False, bar_width=dp(4))
        self.grid = GridLayout(cols=2, size_hint_y=None, spacing=dp(8), padding=dp(8))
        self.grid.bind(minimum_height=self.grid.setter("height"))
        self.scroll.add_widget(self.grid)
        self.add_widget(self.scroll)
        self.scroll.bind(width=self._on_width)

    def _on_width(self, _w, width):
        self.grid.cols = max(1, int(width // dp(170)))

    def set_items(self, items):
        sig = tuple((it["key"], it.get("duration")) for it in items)
        if sig == self._sig:
            return
        self._sig = sig
        self.items = items
        keys = {it["key"] for it in items}
        self.selected &= keys
        for k in [k for k in self.textures if k not in keys]:
            del self.textures[k]
        self.grid.clear_widgets()
        self.tiles = {}
        self.empty.height = 0 if items else dp(90)
        self.empty.opacity = 0 if items else 1
        for it in items:
            ext = os.path.splitext(it["name"])[1].strip(".").upper()[:5]
            tile = Tile(name=it["name"], size_text=core.human_size(it["size"]),
                        duration=it.get("duration") or "", ext_text=ext or "FICHIER",
                        selected=it["key"] in self.selected)
            tile.bind(on_release=lambda t, item=it: self.on_tap(item))
            tex = self.textures.get(it["key"])
            if tex:
                tile.set_texture(tex)
            self.tiles[it["key"]] = tile
            self.grid.add_widget(tile)

    def set_thumb(self, key, tex):
        self.textures[key] = tex
        t = self.tiles.get(key)
        if t:
            t.set_texture(tex)

    def toggle(self, key):
        if key in self.selected:
            self.selected.discard(key)
        else:
            self.selected.add(key)
        t = self.tiles.get(key)
        if t:
            t.selected = key in self.selected

    def selected_items(self):
        return [it for it in self.items if it["key"] in self.selected]


def texture_from_bytes(data):
    try:
        return CoreImage(io.BytesIO(data), ext="jpg").texture
    except Exception:
        return None


class LanTransfertApp(App):
    title = "LanTransfert"

    def build(self):
        Builder.load_string(KV)
        self.ui_queue = queue.Queue()
        self.local_items = []
        self.remote_items = []
        self.copied_paths = {}      # fid -> copie privée (Android) à supprimer au retrait
        self.target_ip = ""
        self.downloader = None
        self.thumb_pending = set()
        self.thumb_attempts = {}
        self._locks = []

        if platform == "android":
            self.dl_dir = os.path.join(self.user_data_dir, "incoming")
        else:
            self.dl_dir = os.path.join(os.path.expanduser("~"), "Downloads")
        os.makedirs(self.dl_dir, exist_ok=True)

        try:
            core.start_http_server()
        except OSError as e:
            self.info("Erreur", f"Port {core.HTTP_PORT} déjà utilisé.\n{e}")
        self.discovery = core.Discovery()

        panel = TabbedPanel(do_default_tab=False, tab_width=dp(150), tab_height=dp(46))
        t1 = TabbedPanelItem(text="Envoyer")
        t1.add_widget(self.build_send())
        t2 = TabbedPanelItem(text="Recevoir")
        t2.add_widget(self.build_recv())
        panel.add_widget(t1)
        panel.add_widget(t2)
        panel.switch_to(t1)

        threading.Thread(target=self.poll_remote, daemon=True).start()
        Clock.schedule_interval(self.process_queue, 0.1)
        Clock.schedule_interval(self.refresh_ip_label, 3)
        return panel

    # ------------------------------------------------------------------ cycle de vie Android
    def on_start(self):
        if platform == "android":
            self.android_setup()

    def on_pause(self):
        return True     # garde l'application (et le serveur) en vie en arrière-plan

    def android_setup(self):
        try:
            from android.permissions import Permission, request_permissions
            request_permissions([Permission.WRITE_EXTERNAL_STORAGE])   # utile seulement Android <= 9
        except Exception:
            pass
        try:
            from jnius import autoclass
            from android.runnable import run_on_ui_thread
            activity = autoclass("org.kivy.android.PythonActivity").mActivity
            Context = autoclass("android.content.Context")
            wifi = activity.getSystemService(Context.WIFI_SERVICE)
            mlock = wifi.createMulticastLock("lantransfert")
            mlock.acquire()
            sdk = autoclass("android.os.Build$VERSION").SDK_INT
            wlock = wifi.createWifiLock(4 if sdk >= 29 else 3, "lantransfert")
            wlock.acquire()
            pm = activity.getSystemService(Context.POWER_SERVICE)
            plock = pm.newWakeLock(1, "lantransfert:wake")
            plock.acquire()
            self._locks = [mlock, wlock, plock]

            @run_on_ui_thread
            def keep_screen_on():
                activity.getWindow().addFlags(128)   # FLAG_KEEP_SCREEN_ON
            keep_screen_on()
        except Exception:
            pass

    # ------------------------------------------------------------------ onglet Envoyer
    def build_send(self):
        box = BoxLayout(orientation="vertical", padding=dp(8), spacing=dp(6))
        self.lbl_ip = Label(text="", size_hint_y=None, height=dp(28), bold=True)
        box.add_widget(self.lbl_ip)
        self.refresh_ip_label()
        box.add_widget(Button(text="+  Ajouter des fichiers", size_hint_y=None, height=dp(56),
                              font_size="17sp", on_release=self.pick_files))
        self.lbl_send = Label(text="Touchez une miniature pour la sélectionner.",
                              size_hint_y=None, height=dp(24), font_size="12sp",
                              color=(0.7, 0.7, 0.7, 1))
        box.add_widget(self.lbl_send)
        self.gallery_send = Gallery(on_tap=lambda it: self.gallery_send.toggle(it["key"]),
                                    empty_text="Aucun fichier partagé pour le moment")
        box.add_widget(self.gallery_send)
        row = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(6))
        row.add_widget(Button(text="Retirer la sélection", on_release=self.remove_selected))
        row.add_widget(Button(text="Tout retirer", on_release=self.remove_all))
        box.add_widget(row)
        return box

    def refresh_ip_label(self, *_):
        ips = self.discovery.my_ips if hasattr(self, "discovery") else core.get_local_ips()
        self.lbl_ip.text = "Votre adresse : " + "  /  ".join(ips[:3])

    def pick_files(self, *_):
        if platform == "android":
            try:
                from androidstorage4kivy import Chooser
                if not hasattr(self, "chooser"):
                    self.chooser = Chooser(self.on_chosen)
                try:
                    self.chooser.choose_content("*/*", multiple=True)
                except TypeError:
                    self.chooser.choose_content()
            except Exception as e:
                self.info("Erreur", f"Sélecteur de fichiers indisponible.\n{e}")
        else:
            self.desktop_pick()

    def on_chosen(self, uris):
        if not uris:
            return
        self.ui_queue.put(("sendstatus", "Préparation des fichiers…"))
        threading.Thread(target=self._copy_uris, args=(list(uris),), daemon=True).start()

    def _copy_uris(self, uris):
        from androidstorage4kivy import SharedStorage
        ss = SharedStorage()
        paths = []
        for u in uris:
            try:
                p = ss.copy_from_shared(u)
                if p:
                    paths.append(p)
            except Exception as e:
                self.ui_queue.put(("errmsg", f"Fichier ignoré : {e}"))
        self.ui_queue.put(("added", paths))

    def desktop_pick(self):
        fc = FileChooserListView(multiselect=True, path=os.path.expanduser("~"))
        box = BoxLayout(orientation="vertical")
        box.add_widget(fc)
        btn = Button(text="Ajouter", size_hint_y=None, height=dp(48))
        box.add_widget(btn)
        pop = Popup(title="Choisir des fichiers", content=box, size_hint=(0.95, 0.9))

        def ok(*_):
            self.add_paths(list(fc.selection))
            pop.dismiss()
        btn.bind(on_release=ok)
        pop.open()

    def add_paths(self, paths):
        for p in paths:
            if os.path.isfile(p):
                item = core.add_shared(p, on_meta=lambda fid: self.ui_queue.put(("localmeta", fid)))
                if item:
                    self.local_items.append(item)
                    if platform == "android":
                        self.copied_paths[item["id"]] = p
        self.gallery_send.set_items(list(self.local_items))
        n = len(self.local_items)
        self.lbl_send.text = f"{n} fichier(s) partagé(s). Touchez une miniature pour la sélectionner."

    def remove_selected(self, *_):
        self._remove({it["id"] for it in self.gallery_send.selected_items()})

    def remove_all(self, *_):
        self._remove({it["id"] for it in self.local_items})

    def _remove(self, ids):
        core.remove_shared(ids)
        for i in ids:
            p = self.copied_paths.pop(i, None)
            if p:
                try:
                    os.remove(p)
                except OSError:
                    pass
        self.local_items = [it for it in self.local_items if it["id"] not in ids]
        self.gallery_send.selected.clear()
        self.gallery_send.set_items(list(self.local_items))
        self.lbl_send.text = f"{len(self.local_items)} fichier(s) partagé(s)."

    def on_local_meta(self, fid):
        it = next((x for x in self.local_items if x["id"] == fid), None)
        if not it:
            return
        m = core.get_meta(fid)
        it["duration"] = m.get("duration")
        self.gallery_send.set_items(list(self.local_items))
        if m.get("thumb"):
            tex = texture_from_bytes(m["thumb"])
            if tex:
                self.gallery_send.set_thumb(it["key"], tex)

    # ------------------------------------------------------------------ onglet Recevoir
    def build_recv(self):
        box = BoxLayout(orientation="vertical", padding=dp(8), spacing=dp(6))
        self.ip_input = TextInput(hint_text="Adresse de l'autre appareil (ex. 192.168.43.1)",
                                  multiline=False, size_hint_y=None, height=dp(44),
                                  write_tab=False, input_type="text")
        self.ip_input.bind(text=lambda i, v: setattr(self, "target_ip", v.strip()))
        box.add_widget(self.ip_input)
        self.lbl_status = Label(text="Recherche de l'autre appareil…", size_hint_y=None,
                                height=dp(24), font_size="12sp", color=(0.7, 0.7, 0.7, 1))
        box.add_widget(self.lbl_status)
        self.gallery_recv = Gallery(on_tap=self.on_tap_remote,
                                    empty_text="Aucun fichier disponible pour le moment")
        box.add_widget(self.gallery_recv)
        row = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(6))
        self.progress = ProgressBar(max=100, value=0)
        row.add_widget(self.progress)
        self.btn_cancel = Button(text="Annuler", size_hint_x=None, width=dp(110),
                                 disabled=True, on_release=self.cancel_download)
        row.add_widget(self.btn_cancel)
        box.add_widget(row)
        self.lbl_progress = Label(text="", size_hint_y=None, height=dp(36), font_size="12sp",
                                  halign="left", valign="middle")
        self.lbl_progress.bind(size=lambda i, v: setattr(i, "text_size", v))
        box.add_widget(self.lbl_progress)
        return box

    def on_tap_remote(self, item):
        if self.downloader is not None:
            self.info("Patientez", "Un téléchargement est déjà en cours.\nUtilisez « Annuler » pour l'arrêter.")
            return
        if not self.target_ip:
            self.info("Adresse manquante", "Saisissez l'adresse de l'autre appareil.")
            return
        self.downloader = core.Downloader()
        self.btn_cancel.disabled = False
        self.progress.value = 0
        self.lbl_progress.text = f"Connexion… {item['name']}"
        threading.Thread(target=self._download, args=(self.target_ip, item, self.downloader),
                         daemon=True).start()

    def cancel_download(self, *_):
        if self.downloader is not None:
            self.btn_cancel.disabled = True
            self.lbl_progress.text = "Annulation en cours…"
            self.downloader.cancel()

    def _download(self, ip, item, dl):
        path = core.unique_path(self.dl_dir, item["name"])

        def progress(got, total, speed):
            if not dl.cancel_event.is_set():
                self.ui_queue.put(("progress", got * 100 / total,
                                   f"{item['name']}\n{core.human_size(got)} / {core.human_size(total)}"
                                   f"  ({core.human_size(speed)}/s)"))
        try:
            status = dl.run(ip, item, path, progress)
            if status == "cancelled":
                self.ui_queue.put(("cancelled",))
            else:
                self.ui_queue.put(("done", self.export_download(path)))
        except Exception as e:
            self.ui_queue.put(("error", str(e)))

    def export_download(self, path):
        """Android : copie le fichier reçu vers le stockage partagé (Téléchargements / Films / Images)."""
        if platform == "android":
            try:
                from androidstorage4kivy import SharedStorage
                SharedStorage().copy_to_shared(path)
                os.remove(path)
                return "Enregistré dans votre galerie / Téléchargements"
            except Exception as e:
                return f"Enregistré dans l'application : {path} ({e})"
        return f"Enregistré : {path}"

    # ------------------------------------------------------------------ liste distante + miniatures
    def poll_remote(self):
        while True:
            ip = self.target_ip
            if not ip:
                d = self.discovery
                if d.peer_ip and time.time() - d.peer_seen < 10:
                    self.ui_queue.put(("autoip", d.peer_ip))
                self.ui_queue.put(("remote", None, "Recherche de l'autre appareil…"))
            else:
                try:
                    files = core.fetch_json(ip, "/list")
                    self.ui_queue.put(("remote", files, f"Connecté à {ip}"))
                except Exception:
                    self.ui_queue.put(("remote", None, f"Impossible de joindre {ip}"))
            time.sleep(1)

    def refresh_remote(self, files):
        items = []
        for f in files:
            f["key"] = f"{f['id']}:{f['name']}:{f['size']}"
            items.append(f)
        if items == self.remote_items:
            return
        self.remote_items = items
        self.gallery_recv.set_items(items)
        self.request_thumbs()

    def request_thumbs(self, *_):
        ip = self.target_ip
        if not ip:
            return
        for it in self.remote_items:
            k = it["key"]
            if (not it.get("thumb") or k in self.gallery_recv.textures or k in self.thumb_pending
                    or self.thumb_attempts.get(k, 0) >= 4):
                continue
            self.thumb_pending.add(k)
            threading.Thread(target=self._fetch_thumb, args=(ip, it), daemon=True).start()

    def _fetch_thumb(self, ip, it):
        try:
            self.ui_queue.put(("thumb", it["key"], core.fetch_bytes(ip, f"/thumb/{it['id']}")))
        except Exception:
            self.ui_queue.put(("thumbfail", it["key"]))

    # ------------------------------------------------------------------ file de messages (threads -> interface)
    def process_queue(self, _dt):
        try:
            while True:
                msg = self.ui_queue.get_nowait()
                kind = msg[0]
                if kind == "autoip":
                    if not self.ip_input.text.strip():
                        self.ip_input.text = msg[1]
                elif kind == "remote":
                    self.lbl_status.text = msg[2]
                    self.refresh_remote(msg[1] if msg[1] is not None else [])
                elif kind == "progress":
                    if self.downloader is not None:
                        self.progress.value = msg[1]
                        self.lbl_progress.text = msg[2]
                elif kind == "done":
                    self.finish_download(100, "Terminé. " + msg[1])
                elif kind == "cancelled":
                    self.finish_download(0, "Téléchargement annulé")
                elif kind == "error":
                    self.finish_download(0, "")
                    self.info("Erreur de téléchargement", msg[1])
                elif kind == "thumb":
                    self.thumb_pending.discard(msg[1])
                    tex = texture_from_bytes(msg[2])
                    if tex:
                        self.gallery_recv.set_thumb(msg[1], tex)
                elif kind == "thumbfail":
                    self.thumb_pending.discard(msg[1])
                    self.thumb_attempts[msg[1]] = self.thumb_attempts.get(msg[1], 0) + 1
                    Clock.schedule_once(self.request_thumbs, 2)
                elif kind == "localmeta":
                    self.on_local_meta(msg[1])
                elif kind == "added":
                    self.add_paths(msg[1])
                elif kind == "sendstatus":
                    self.lbl_send.text = msg[1]
                elif kind == "errmsg":
                    self.lbl_send.text = msg[1]
        except queue.Empty:
            pass

    def finish_download(self, pct, text):
        self.downloader = None
        self.btn_cancel.disabled = True
        self.progress.value = pct
        self.lbl_progress.text = text

    def info(self, title, text):
        lbl = Label(text=text, halign="center")
        lbl.bind(size=lambda i, v: setattr(i, "text_size", (v[0] - dp(10), None)))
        Popup(title=title, content=lbl, size_hint=(0.85, 0.4)).open()


if __name__ == "__main__":
    LanTransfertApp().run()
