#!/usr/bin/env python3

import argparse
import tkinter as tk
from tkinter import filedialog, messagebox

from gui import App
from tagger import FrameStore
from telemetry_loader import load_shots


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