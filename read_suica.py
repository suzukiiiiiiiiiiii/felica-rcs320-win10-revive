"""CLI tool to read Suica/FeliCa card balance & history via felica_reader.py."""

import argparse
import sys
import time

from felica_reader import FeliCaReader


def format_delta(delta: int | None) -> str:
    if delta is None:
        return "      -"
    sign = "+" if delta > 0 else ""
    return f"{sign}{delta:>6,d}円"


def main() -> int:
    parser = argparse.ArgumentParser(description="Read Suica/FeliCa card balance and history")
    parser.add_argument("--check-only", action="store_true", help="Only verify library init and reader open")
    parser.add_argument("--timeout", type=float, default=20.0, help="Polling timeout in seconds")
    args = parser.parse_args()

    reader = FeliCaReader()
    try:
        reader.open()
    except Exception as exc:
        print(f"Reader open failed: {exc}")
        return 0 if args.check_only else 2

    print("Reader/Writer opened! (FeliCaLibrary_x64)")
    try:
        if args.check_only:
            return 0

        print(f"Please place your Suica/FeliCa card on the reader (timeout={args.timeout:.0f}s)...")
        deadline = time.monotonic() + args.timeout
        while time.monotonic() < deadline:
            summary = reader.read_card_summary()
            if summary is not None:
                print()
                print(f"カード種別 : {summary.card_type} (SystemCode: 0x{summary.system_code:04X})")
                print(f"IDm        : {summary.idm_hex}")
                print(f"PMm        : {summary.pmm_hex}")
                if summary.balance is not None:
                    print(f"現在残高   : ¥{summary.balance:,}")
                if summary.history:
                    print()
                    print(f"{'No':>2}  {'日付':<10}  {'種別':<18}  {'区間 / 駅':<20}  {'増減':>8}  {'残高':>8}  {'端末'}")
                    print("-" * 92)
                    for idx, h in enumerate(summary.history, start=1):
                        print(
                            f"{idx:>2}  {h.date_str:<10}  {h.proc_name:<18}  {h.route_str:<20}  "
                            f"{format_delta(h.delta):>8}  {h.balance:>6,d}円  {h.device_name}"
                        )
                return 0
            time.sleep(0.25)

        print("Timeout: No FeliCa card detected.")
        return 3
    finally:
        reader.close()


if __name__ == "__main__":
    sys.exit(main())
