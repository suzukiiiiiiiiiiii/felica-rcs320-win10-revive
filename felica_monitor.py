"""Resident desktop standby popup monitor for FeliCa / Suica cards."""

from __future__ import annotations

import argparse
import queue
import threading
import time
import tkinter as tk
from dataclasses import dataclass
from datetime import datetime
from tkinter import ttk
from typing import Optional

from felica_reader import (
    CardSummary,
    FeliCaReader,
    TransitHistoryEntry,
    mask_idm,
)


BG = "#12151C"
CARD_BG = "#1B202B"
ACCENT = "#38BDF8"
GREEN = "#34D399"
RED = "#F87171"
TEXT = "#F1F5F9"
MUTED = "#94A3B8"
BORDER = "#2B3344"


@dataclass
class MonitorEvent:
    kind: str  # "status", "card", "removed", "error"
    message: str = ""
    summary: Optional[CardSummary] = None


def build_sample_summary() -> CardSummary:
    entries = [
        TransitHistoryEntry(
            block_index=0,
            date_str="2026-12-07",
            device_code=0x16,
            device_name="改札機",
            proc_code=0x01,
            proc_name="運賃支払(改札出場)",
            in_line=0,
            in_station=0,
            out_line=0,
            out_station=0,
            balance=2480,
            seq=102,
            region=0,
            route_str="東京 → 渋谷",
            delta=-220,
        ),
        TransitHistoryEntry(
            block_index=1,
            date_str="2026-12-06",
            device_code=0x07,
            device_name="券売機",
            proc_code=0x02,
            proc_name="チャージ",
            in_line=0,
            in_station=0,
            out_line=0,
            out_station=0,
            balance=2700,
            seq=101,
            region=0,
            route_str="新宿",
            delta=1000,
        ),
    ]
    return CardSummary(
        card_type="交通系IC (Suica等)",
        system_code=0x0003,
        idm_hex="0101000000000001",
        pmm_hex="100B4B4200000000",
        balance=2480,
        history=entries,
    )


class FeliCaMonitorApp:
    """Tkinter standby & popup window for FeliCa taps."""

    def __init__(self, root: tk.Tk, auto_hide_seconds: int = 10, start_minimized: bool = False) -> None:
        self.root = root
        self.auto_hide_seconds = auto_hide_seconds
        self.events: queue.Queue[MonitorEvent] = queue.Queue()
        self.stop_event = threading.Event()
        self.worker: Optional[threading.Thread] = None

        self.current_summary: Optional[CardSummary] = None
        self.hide_deadline: Optional[float] = None
        self.mask_var = tk.BooleanVar(value=False)
        self.pin_var = tk.BooleanVar(value=False)
        self.status_var = tk.StringVar(value="FeliCa リーダー初期化中...")
        self.badge_var = tk.StringVar(value="STANDBY")
        self.balance_var = tk.StringVar(value="¥ ---")
        self.idm_var = tk.StringVar(value="IDm: ----")
        self.pmm_var = tk.StringVar(value="PMm: ----")
        self.time_var = tk.StringVar(value="最終検出: --:--:--")
        self.countdown_var = tk.StringVar(value="")

        self._setup_window()
        self._build_ui()

        if start_minimized:
            self.enter_standby()
        else:
            self._position_bottom_right(680, 460)

    def _setup_window(self) -> None:
        self.root.title("FeliCa 待機モニター (VGP-UKB1JP / PaSoRi)")
        self.root.configure(bg=BG)
        self.root.resizable(False, False)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(
            "Dark.Treeview",
            background=CARD_BG,
            foreground=TEXT,
            fieldbackground=CARD_BG,
            bordercolor=BORDER,
            rowheight=24,
            font=("Meiryo UI", 9),
        )
        style.configure(
            "Dark.Treeview.Heading",
            background="#232A38",
            foreground=ACCENT,
            relief="flat",
            font=("Meiryo UI", 9, "bold"),
        )
        style.map("Dark.Treeview", background=[("selected", "#2A3950")], foreground=[("selected", TEXT)])

    def _position_bottom_right(self, width: int, height: int) -> None:
        self.root.update_idletasks()
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        x = max(12, sw - width - 20)
        y = max(12, sh - height - 64)
        self.root.geometry(f"{width}x{height}+{x}+{y}")

    def _build_ui(self) -> None:
        outer = tk.Frame(self.root, bg=BG, padx=14, pady=12)
        outer.pack(fill="both", expand=True)

        # Header
        header = tk.Frame(outer, bg=BG)
        header.pack(fill="x", pady=(0, 8))

        self.badge_lbl = tk.Label(
            header,
            textvariable=self.badge_var,
            bg="#1E293B",
            fg=ACCENT,
            font=("Meiryo UI", 9, "bold"),
            padx=8,
            pady=3,
        )
        self.badge_lbl.pack(side="left")

        tk.Label(
            header,
            textvariable=self.status_var,
            bg=BG,
            fg=MUTED,
            font=("Meiryo UI", 9),
            padx=8,
        ).pack(side="left", fill="x", expand=True)

        tk.Label(
            header,
            textvariable=self.time_var,
            bg=BG,
            fg=MUTED,
            font=("Meiryo UI", 8),
        ).pack(side="right")

        # Balance + Card ID panel
        card_frame = tk.Frame(outer, bg=CARD_BG, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=10)
        card_frame.pack(fill="x", pady=(0, 8))

        top_row = tk.Frame(card_frame, bg=CARD_BG)
        top_row.pack(fill="x")

        tk.Label(
            top_row,
            text="残高",
            bg=CARD_BG,
            fg=MUTED,
            font=("Meiryo UI", 10),
        ).pack(side="left", anchor="s", pady=(0, 4))

        tk.Label(
            top_row,
            textvariable=self.balance_var,
            bg=CARD_BG,
            fg=GREEN,
            font=("Meiryo UI", 24, "bold"),
            padx=10,
        ).pack(side="left")

        id_col = tk.Frame(top_row, bg=CARD_BG)
        id_col.pack(side="right", anchor="e")

        tk.Label(id_col, textvariable=self.idm_var, bg=CARD_BG, fg=TEXT, font=("Consolas", 9)).pack(anchor="e")
        tk.Label(id_col, textvariable=self.pmm_var, bg=CARD_BG, fg=MUTED, font=("Consolas", 8)).pack(anchor="e")

        # History table
        table_frame = tk.Frame(outer, bg=CARD_BG, highlightbackground=BORDER, highlightthickness=1)
        table_frame.pack(fill="both", expand=True, pady=(0, 8))

        cols = ("date", "proc", "route", "delta", "balance", "device")
        self.tree = ttk.Treeview(table_frame, columns=cols, show="headings", height=9, style="Dark.Treeview")
        self.tree.heading("date", text="日付")
        self.tree.heading("proc", text="種別")
        self.tree.heading("route", text="区間 / 駅")
        self.tree.heading("delta", text="増減")
        self.tree.heading("balance", text="残高")
        self.tree.heading("device", text="端末")

        self.tree.column("date", width=82, anchor="center", stretch=False)
        self.tree.column("proc", width=132, anchor="w", stretch=False)
        self.tree.column("route", width=176, anchor="w", stretch=True)
        self.tree.column("delta", width=74, anchor="e", stretch=False)
        self.tree.column("balance", width=70, anchor="e", stretch=False)
        self.tree.column("device", width=90, anchor="w", stretch=True)

        vsb = ttk.Scrollbar(table_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        # Footer controls
        footer = tk.Frame(outer, bg=BG)
        footer.pack(fill="x")

        tk.Checkbutton(
            footer,
            text="IDm・駅名を伏せ字",
            variable=self.mask_var,
            command=self._refresh_privacy,
            bg=BG,
            fg=TEXT,
            selectcolor=CARD_BG,
            activebackground=BG,
            activeforeground=TEXT,
            font=("Meiryo UI", 9),
        ).pack(side="left")

        tk.Checkbutton(
            footer,
            text="表示を固定",
            variable=self.pin_var,
            command=self._on_pin_toggle,
            bg=BG,
            fg=TEXT,
            selectcolor=CARD_BG,
            activebackground=BG,
            activeforeground=TEXT,
            font=("Meiryo UI", 9),
        ).pack(side="left", padx=(8, 0))

        tk.Label(
            footer,
            textvariable=self.countdown_var,
            bg=BG,
            fg=MUTED,
            font=("Meiryo UI", 8),
        ).pack(side="left", padx=(10, 0))

        tk.Button(
            footer,
            text="終了",
            command=self.on_close,
            bg="#2B3344",
            fg=TEXT,
            relief="flat",
            padx=10,
            pady=3,
            font=("Meiryo UI", 9),
        ).pack(side="right")

        tk.Button(
            footer,
            text="最小化して待機",
            command=self.enter_standby,
            bg="#1E3A5F",
            fg=TEXT,
            relief="flat",
            padx=10,
            pady=3,
            font=("Meiryo UI", 9),
        ).pack(side="right", padx=(0, 6))

    def _on_pin_toggle(self) -> None:
        if self.pin_var.get():
            self.hide_deadline = None
            self.countdown_var.set("固定中")
        elif self.current_summary is not None:
            self.hide_deadline = time.monotonic() + self.auto_hide_seconds

    def _refresh_ids(self) -> None:
        if self.current_summary is None:
            return
        idm = mask_idm(self.current_summary.idm_hex) if self.mask_var.get() else self.current_summary.idm_hex
        self.idm_var.set(f"IDm: {idm}")
        self.pmm_var.set(f"PMm: {self.current_summary.pmm_hex}")

    def _mask_route(self, h: TransitHistoryEntry) -> str:
        if not self.mask_var.get():
            return h.route_str
        if h.in_station_name or h.out_station_name:
            return "**** → ****" if " → " in h.route_str else "****"
        return h.route_str

    def _refresh_history_rows(self) -> None:
        for row in self.tree.get_children():
            self.tree.delete(row)

        if self.current_summary is None:
            return

        if self.current_summary.history:
            for h in self.current_summary.history:
                if h.delta is None:
                    delta_s = "-"
                elif h.delta > 0:
                    delta_s = f"+{h.delta:,}円"
                else:
                    delta_s = f"{h.delta:,}円"
                self.tree.insert(
                    "",
                    "end",
                    values=(h.date_str, h.proc_name, self._mask_route(h), delta_s, f"{h.balance:,}円", h.device_name),
                )
        else:
            self.tree.insert("", "end", values=("-", "履歴データなし (FeliCa IDmのみ取得)", "-", "-", "-", "-"))

    def _refresh_privacy(self) -> None:
        self._refresh_ids()
        self._refresh_history_rows()

    def show_card(self, summary: CardSummary) -> None:
        self.current_summary = summary
        self.badge_var.set(summary.card_type)
        self.badge_lbl.configure(bg="#0F3D3E", fg=GREEN)
        self.status_var.set("カードを検出しました")
        self.time_var.set(f"最終検出: {datetime.now():%H:%M:%S}")
        self.balance_var.set(f"¥{summary.balance:,}" if summary.balance is not None else "読取対象外")
        self._refresh_ids()
        self._refresh_history_rows()

        self._position_bottom_right(680, 460)
        self.root.deiconify()
        self.root.attributes("-topmost", True)
        self.root.lift()

        if not self.pin_var.get():
            self.hide_deadline = time.monotonic() + self.auto_hide_seconds
        else:
            self.hide_deadline = None
            self.countdown_var.set("固定中")

    def enter_standby(self) -> None:
        self.hide_deadline = None
        self.countdown_var.set("")
        self.root.attributes("-topmost", False)
        self.root.iconify()

    def start_worker(self) -> None:
        self.worker = threading.Thread(target=self._poll_loop, daemon=True)
        self.worker.start()
        self.root.after(100, self._tick)

    def _poll_loop(self) -> None:
        reader = FeliCaReader()
        last_idm: Optional[str] = None
        miss_count = 0

        while not self.stop_event.is_set():
            try:
                if not reader._opened:
                    reader.open()
                    self.events.put(MonitorEvent(kind="status", message="FeliCa 待機中… カードをかざしてください"))

                summary = reader.read_card_summary()
                if summary is not None:
                    miss_count = 0
                    if summary.idm_hex != last_idm:
                        last_idm = summary.idm_hex
                        self.events.put(MonitorEvent(kind="card", summary=summary))
                else:
                    if last_idm is not None:
                        miss_count += 1
                        if miss_count >= 3:
                            last_idm = None
                            miss_count = 0
                            self.events.put(MonitorEvent(kind="removed"))
            except Exception as exc:
                reader.close()
                last_idm = None
                miss_count = 0
                self.events.put(MonitorEvent(kind="error", message=f"再接続待機中: {exc}"))
                self.stop_event.wait(1.5)
                continue

            self.stop_event.wait(0.28)

        reader.close()

    def _tick(self) -> None:
        while True:
            try:
                ev = self.events.get_nowait()
            except queue.Empty:
                break

            if ev.kind == "status":
                self.badge_var.set("STANDBY")
                self.badge_lbl.configure(bg="#1E293B", fg=ACCENT)
                self.status_var.set(ev.message)
            elif ev.kind == "card" and ev.summary is not None:
                self.show_card(ev.summary)
            elif ev.kind == "removed":
                self.status_var.set("FeliCa 待機中… (次のタッチ受付可)")
            elif ev.kind == "error":
                self.badge_var.set("ERROR")
                self.badge_lbl.configure(bg="#3B1D24", fg=RED)
                self.status_var.set(ev.message)

        if self.hide_deadline is not None and not self.pin_var.get():
            rem = self.hide_deadline - time.monotonic()
            if rem <= 0:
                self.enter_standby()
            else:
                self.countdown_var.set(f"{rem:.0f}秒後に待機へ")

        if not self.stop_event.is_set():
            self.root.after(150, self._tick)

    def on_close(self) -> None:
        self.stop_event.set()
        self.root.destroy()


def main() -> int:
    parser = argparse.ArgumentParser(description="FeliCa standby popup monitor")
    parser.add_argument("--auto-hide", type=int, default=10, help="Seconds before returning to minimized standby")
    parser.add_argument("--minimized", action="store_true", help="Start minimized in standby mode")
    parser.add_argument("--smoke-test", action="store_true", help="Render sample UI and exit immediately")
    args = parser.parse_args()

    root = tk.Tk()
    app = FeliCaMonitorApp(root, auto_hide_seconds=args.auto_hide, start_minimized=args.minimized)
    if args.smoke_test:
        app.show_card(build_sample_summary())
        root.update_idletasks()
        root.update()
        root.destroy()
        print("felica_monitor smoke-test OK")
        return 0

    app.start_worker()
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
