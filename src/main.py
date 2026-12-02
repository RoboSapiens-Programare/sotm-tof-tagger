#!/usr/bin/env python3

import argparse
import json
import os
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image, ImageTk

DEFAULT_FPS = 120.0
DISPLAY_W, DISPLAY_H = 960, 540
CACHE_FRAMES = 300
FRAMES_BEHIND = 100
PLAY_DELAY_MS = 40
AUTOSAVE_SUFFIX = "_session_autosave.json"


def load_shots(path):
    with open(path, encoding="utf-8") as f:
        events = json.load(f)
    shots = [e for e in events if e.get("action") == "shoot"]
    return sorted(shots, key=lambda e: e["millis"])


def parse_fps(text: str) -> Optional[float]:
    try:
        fps = float(text.replace(",", "."))
    except ValueError:
        return None
    return fps if 0 < fps < 1e6 else None


class FrameStore:

    def __init__(self, path):
        self.cap = cv2.VideoCapture(path)
        if not self.cap.isOpened():
            raise IOError(f"Cannot open video: {path}")
        self.total = int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT))
        w = int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        h = int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        if self.total <= 0 or w <= 0 or h <= 0:
            raise IOError("Video has no readable frames")
        scale = min(DISPLAY_W / w, DISPLAY_H / h)
        self.size = (int(w * scale), int(h * scale))
        self.cache = {}

    def get(self, idx):
        idx = max(0, min(idx, self.total - 1))
        if idx not in self.cache:
            self.load_window(idx)
        if not self.cache:
            return None
        idx = min(idx, max(self.cache))
        return idx, cv2.imdecode(self.cache[idx], cv2.IMREAD_COLOR)

    def load_window(self, idx):
        start = max(0, idx - FRAMES_BEHIND)
        end = min(self.total, start + CACHE_FRAMES)
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, start)
        self.cache = {}
        for i in range(start, end):
            ok, frame = self.cap.read()
            if not ok:
                self.total = i
                break
            small = cv2.resize(frame, self.size, interpolation=cv2.INTER_AREA)
            self.cache[i] = cv2.imencode(".jpg", small)[1]

    def release(self):
        self.cap.release()


def add_buttons(parent, items):
    for text, command in items:
        ttk.Button(parent, text=text, command=command, takefocus=False).pack(side="left", padx=2)


class App:
    def __init__(self, root, video: str, telemetry: str, shots, store):
        self.root, self.shots, self.store = root, shots, store
        self.video = os.path.abspath(video)
        self.telemetry = os.path.abspath(telemetry)
        self.autosave_path = os.path.splitext(self.video)[0] + AUTOSAVE_SUFFIX

        self.fps = DEFAULT_FPS
        self.marks: List[List[Optional[int]]] = [[None, None] for _ in shots]
        self.saved: Dict[int, Tuple[int, int]] = {}
        self.frame = 0
        self.rows = []
        self.playing = False
        self.updating = False
        self.canvas: tk.Canvas
        self.image_id: int
        self.photo: ImageTk.PhotoImage
        self.scale: ttk.Scale
        self.fps_var: tk.StringVar
        self.fps_entry: tk.Entry
        self.info: ttk.Label
        self.shot_label: ttk.Label
        self.msg: ttk.Label
        self.header: ttk.Label
        self.listbox: tk.Listbox
        restored = self.restore()
        self.cur = next((i for i in range(len(shots)) if i not in self.saved), len(shots) - 1)

        self.build_ui()
        self.refresh_list()
        self.goto(0)
        self.select(self.cur)
        if restored:
            self.say(f"Restored previous session: {len(self.saved)} saved shot(s).")
        root.protocol("WM_DELETE_WINDOW", self.on_close)

    def build_ui(self):
        root = self.root
        root.title("FTC SOTM TOF Video Tagger")
        left = ttk.Frame(root)
        left.pack(side="left", padx=6, pady=6)
        right = ttk.Frame(root)
        right.pack(side="right", fill="y", padx=6, pady=6)

        w, h = self.store.size
        self.canvas = tk.Canvas(left, width=w, height=h, bg="black")
        self.canvas.pack()
        self.image_id = self.canvas.create_image(0, 0, anchor="nw")

        self.scale = ttk.Scale(left, from_=0, to=max(1, self.store.total - 1),
                               command=self.on_scale, takefocus=False)
        self.scale.pack(fill="x")
        self.scale.bind("<ButtonRelease-1>", self.on_scrub)

        nav = ttk.Frame(left)
        nav.pack(fill="x", pady=4)
        add_buttons(nav, [("-10 (Q)", lambda: self.step(-10)), ("-1 (A)", lambda: self.step(-1)),
                          ("Play/Pause (Space)", self.toggle_play),
                          ("+1 (D)", lambda: self.step(1)), ("+10 (E)", lambda: self.step(10))])
        ttk.Label(nav, text="FPS:").pack(side="left", padx=(12, 2))
        self.fps_var = tk.StringVar(value=f"{self.fps:g}")
        self.fps_entry = tk.Entry(nav, textvariable=self.fps_var, width=8)
        self.fps_entry.pack(side="left")
        self.fps_entry.bind("<Return>", self.on_fps_return)
        self.fps_entry.bind("<FocusOut>", self.on_fps_focus_out)

        self.info = ttk.Label(left)
        self.info.pack(anchor="w")

        box = ttk.LabelFrame(left, text="Active shot")
        box.pack(fill="x", pady=6)
        self.shot_label = ttk.Label(box, justify="left")
        self.shot_label.pack(anchor="w", padx=6, pady=4)
        row = ttk.Frame(box)
        row.pack(anchor="w", padx=4, pady=2)
        add_buttons(row, [("Mark Launch (Z)", lambda: self.mark(0)), ("Mark Land (X)", lambda: self.mark(1)),
                          ("Save Shot (Enter)", self.save_shot)])
        row = ttk.Frame(box)
        row.pack(anchor="w", padx=4, pady=(2, 6))
        add_buttons(row, [("Prev Shot (P)", lambda: self.select(self.cur - 1)),
                          ("Next Shot (N)", lambda: self.select(self.cur + 1)),
                          ("Skip Shot (S)", self.skip_shot)])

        self.msg = ttk.Label(left, wraplength=w, justify="left")
        self.msg.pack(anchor="w")

        self.header = ttk.Label(right)
        self.header.pack(anchor="w")
        list_frame = ttk.Frame(right)
        list_frame.pack(fill="both", expand=True, pady=4)
        scrollbar = tk.Scrollbar(list_frame)
        scrollbar.pack(side="right", fill="y")
        self.listbox = tk.Listbox(list_frame, width=58, exportselection=False,
                                  yscrollcommand=scrollbar.set)
        self.listbox.pack(side="left", fill="both", expand=True)
        scrollbar.config(command=self.listbox.yview)
        self.listbox.bind("<<ListboxSelect>>", self.on_list_select)
        ttk.Button(right, text="Delete / Remove Selected (Del)", command=self.delete_selected,
                   takefocus=False).pack(fill="x", pady=2)
        ttk.Button(right, text="Export JSON", command=self.export_json,
                   takefocus=False).pack(fill="x", pady=2)

        hotkeys = {"<Left>": lambda: self.step(-1), "<Right>": lambda: self.step(1),
                   "<Shift-Left>": lambda: self.step(-10), "<Shift-Right>": lambda: self.step(10),
                   "<space>": self.toggle_play, "<Return>": self.save_shot,
                   "<Delete>": self.delete_selected}
        letters = {"a": lambda: self.step(-1), "d": lambda: self.step(1),
                   "q": lambda: self.step(-10), "e": lambda: self.step(10),
                   "z": lambda: self.mark(0), "x": lambda: self.mark(1),
                   "n": lambda: self.select(self.cur + 1), "p": lambda: self.select(self.cur - 1),
                   "s": self.skip_shot}
        for key, command in letters.items():
            hotkeys[f"<{key}>"] = command
            hotkeys[f"<{key.upper()}>"] = command
        for sequence, command in hotkeys.items():
            root.bind(sequence, lambda _event, fn=command: self.on_key(fn))
        root.bind("<Button-1>", self.on_click)
        self.fps_var.trace_add("write", self.on_fps_typed)
        root.focus_set()

    def on_key(self, action):
        if not isinstance(self.root.focus_get(), tk.Entry):
            action()

    def on_click(self, event):
        if event.widget is not self.fps_entry:
            self.root.focus_set()

    def say(self, text):
        self.msg.config(text=text)

    def seconds(self, frames: int) -> float:
        return frames / self.fps

    def goto(self, idx):
        result = self.store.get(idx)
        if result is None:
            self.say("Could not read that frame.")
            return
        self.frame, bgr = result
        rgb = np.asarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
        self.photo = ImageTk.PhotoImage(Image.fromarray(rgb))
        self.canvas.itemconfig(self.image_id, image=self.photo)
        self.scale.config(to=max(1, self.store.total - 1))
        self.updating = True
        self.scale.set(self.frame)
        self.updating = False
        self.refresh_info()

    def step(self, n):
        self.goto(self.frame + n)

    def on_scale(self, value):
        if not self.updating:
            self.refresh_info(int(float(value)))

    def on_scrub(self, _event):
        self.goto(int(float(self.scale.get())))
        self.root.focus_set()

    def toggle_play(self):
        self.playing = not self.playing
        if self.playing:
            self.play_tick()

    def play_tick(self):
        if not self.playing:
            return
        if self.frame >= self.store.total - 1:
            self.playing = False
            return
        self.step(1)
        self.root.after(PLAY_DELAY_MS, self.play_tick)

    def refresh_info(self, frame: Optional[int] = None):
        frame = self.frame if frame is None else frame
        self.info.config(text=f"Frame {frame} / {self.store.total - 1}    "
                              f"t = {frame / self.fps:.4f} s    (fps {self.fps:g})")

    def refresh_shot(self):
        i, s = self.cur, self.shots[self.cur]
        launch, land = self.marks[i]
        marks = (f"launch frame: {'-' if launch is None else launch}    "
                 f"land frame: {'-' if land is None else land}")
        if launch is not None and land is not None:
            marks += (f"    tof = {self.seconds(land - launch):.4f} s" if land > launch
                      else "    (land must be after launch)")
        self.shot_label.config(text="\n".join([
            f"Shot {i + 1} of {len(self.shots)}" + ("   [saved]" if i in self.saved else ""),
            f"distance {s['distance']:.3f} m    shooter_velocity {s['shooter_velocity']:.1f}    "
            f"battery {s['battery_voltage']:.2f} V    millis {s['millis']:.0f}",
            f"velocity {s['velocity']:.3f}    x_velocity {s['x_velocity']:.3f}    "
            f"y_velocity {s['y_velocity']:.3f}",
            marks]))

    def refresh_list(self):
        self.listbox.delete(0, "end")
        self.rows = sorted(self.saved)
        for i in self.rows:
            s, (launch, land) = self.shots[i], self.saved[i]
            self.listbox.insert(
                "end", f"#{i + 1} | d={s['distance']:.2f}m | v_s={s['shooter_velocity']:.0f} | "
                       f"vx={s['x_velocity']:.2f}, vy={s['y_velocity']:.2f} | "
                       f"tof={self.seconds(land - launch):.3f}s")
        self.header.config(text=f"Saved: {len(self.saved)} / {len(self.shots)} shots")

    def on_fps_typed(self, *_):
        fps = parse_fps(self.fps_var.get())
        if fps is None:
            self.fps_entry.config(fg="red")
            return
        self.fps_entry.config(fg="black")
        if fps != self.fps:
            self.fps = fps
            self.refresh_info()
            self.refresh_shot()
            self.refresh_list()
            self.autosave()

    def on_fps_return(self, _event):
        self.root.focus_set()
        return "break"

    def on_fps_focus_out(self, _event):
        if parse_fps(self.fps_var.get()) is None:
            self.say(f"Invalid FPS, keeping {self.fps:g}.")
        self.fps_var.set(f"{self.fps:g}")

    def select(self, i):
        if not 0 <= i < len(self.shots):
            return
        self.cur = i
        if self.marks[i][0] is not None:
            self.goto(self.marks[i][0])
        self.refresh_shot()

    def on_list_select(self, _event):
        selection = self.listbox.curselection()
        if selection:
            i = self.rows[selection[0]]
            launch, land = self.saved[i]
            self.marks[i] = [launch, land]
            self.select(i)
            self.root.focus_set()

    def mark(self, which):
        self.marks[self.cur][which] = self.frame
        self.refresh_shot()
        self.autosave()
        self.say("Launch frame marked." if which == 0 else "Land frame marked.")

    def save_shot(self):
        launch, land = self.marks[self.cur]
        if launch is None or land is None:
            messagebox.showwarning("Incomplete", "Mark both the launch and the land frame first.")
            return
        if land <= launch:
            messagebox.showwarning("Invalid", "The land frame must be after the launch frame.")
            return
        if not self.confirm_timing(self.cur, launch):
            return
        self.saved[self.cur] = (launch, land)
        self.refresh_list()
        self.refresh_shot()
        self.autosave()
        self.select(self.cur + 1)
        self.say(f"Saved shot with tof = {self.seconds(land - launch):.4f} s.")

    def confirm_timing(self, i: int, launch: int) -> bool:
        others = [j for j in self.saved if j != i]
        if not others:
            return True
        j = min(others, key=lambda k: abs(k - i))
        video_gap = self.seconds(abs(launch - self.saved[j][0]))
        telemetry_gap = abs(float(self.shots[i]["millis"]) - float(self.shots[j]["millis"])) / 1000.0
        if abs(video_gap - telemetry_gap) <= 0.25 + 0.1 * telemetry_gap:
            return True
        return messagebox.askyesno(
            "Timing mismatch",
            f"Gap to shot #{j + 1}: {video_gap:.2f} s in the video vs {telemetry_gap:.2f} s "
            "in the telemetry.\nWrong shot or wrong frame? Save anyway?")

    def skip_shot(self):
        if self.cur not in self.saved:
            self.marks[self.cur] = [None, None]
        self.select(self.cur + 1)

    def delete_selected(self):
        selection = self.listbox.curselection()
        if not selection:
            self.say("Select a saved shot in the list first.")
            return
        i = self.rows[selection[0]]
        del self.saved[i]
        self.marks[i] = [None, None]
        self.refresh_list()
        self.refresh_shot()
        self.autosave()
        self.say(f"Removed shot {i + 1}.")

    def autosave(self):
        data = {"video": self.video, "telemetry": self.telemetry, "fps": self.fps,
                "marks": self.marks, "saved": {str(k): list(v) for k, v in self.saved.items()}}
        try:
            with open(self.autosave_path, "w", encoding="utf-8") as f:
                json.dump(data, f)
        except OSError as e:
            self.say(f"Autosave failed: {e}")

    def restore(self):
        try:
            with open(self.autosave_path, encoding="utf-8") as f:
                data = json.load(f)
            if (data["video"] != self.video or data["telemetry"] != self.telemetry
                    or len(data["marks"]) != len(self.shots)):
                return False
            self.marks = data["marks"]
            self.saved = {int(k): (int(v[0]), int(v[1])) for k, v in data["saved"].items()
                          if int(k) < len(self.shots)}
            self.fps = float(data["fps"])
            return True
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def export_json(self):
        out = [{"distance": float(self.shots[i]["distance"]),
                "tof": round(self.seconds(land - launch), 6)}
               for i, (launch, land) in sorted(self.saved.items())]
        if not out:
            messagebox.showinfo("Export JSON", "No saved shots to export yet.")
            return
        path = filedialog.asksaveasfilename(title="Export JSON", defaultextension=".json",
                                            initialfile="tof_data.json",
                                            filetypes=[("JSON", "*.json")])
        if not path:
            return
        with open(path, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=2)
        self.say(f"Exported {len(out)} shot(s) to {path}")

    def on_close(self):
        self.playing = False
        self.autosave()
        self.store.release()
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description="FTC SOTM TOF video tagging tool")
    parser.add_argument("--video", help="path to the .mp4 video")
    parser.add_argument("--telemetry", help="path to telemetry.json")
    args = parser.parse_args()

    root = tk.Tk()
    root.withdraw()
    video = args.video or filedialog.askopenfilename(
        title="Select video", filetypes=[("MP4 video", "*.mp4"), ("All files", "*.*")])
    telemetry = args.telemetry or filedialog.askopenfilename(
        title="Select telemetry.json", filetypes=[("JSON", "*.json"), ("All files", "*.*")])
    if not video or not telemetry:
        return
    try:
        shots = load_shots(telemetry)
        if not shots:
            raise ValueError('no "shoot" entries found in the telemetry file')
        store = FrameStore(video)
    except (OSError, ValueError, KeyError, TypeError) as e:
        messagebox.showerror("Error", f"Could not load the files: {e!r}")
        return
    root.deiconify()
    App(root, video, telemetry, shots, store)
    root.mainloop()

if __name__ == "__main__":
    main()