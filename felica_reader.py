"""Core FeliCa & Suica/Transit IC reader backed by extracted 64-bit felica.dll."""

from __future__ import annotations

import csv
import ctypes
import functools
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


SYSTEM_CODE_TRANSIT = 0x0003
SYSTEM_CODE_ANY = 0xFFFF
SERVICE_TRANSIT_HISTORY = 0x090F


class POLLING(ctypes.Structure):
    _fields_ = [
        ("system_code", ctypes.POINTER(ctypes.c_ubyte)),
        ("time_slot", ctypes.c_ubyte),
    ]


class CARD_INFO(ctypes.Structure):
    _fields_ = [
        ("card_idm", ctypes.POINTER(ctypes.c_ubyte)),
        ("card_pmm", ctypes.POINTER(ctypes.c_ubyte)),
    ]


class INSTR_READ_BLOCK(ctypes.Structure):
    _fields_ = [
        ("card_idm", ctypes.POINTER(ctypes.c_ubyte)),
        ("number_of_services", ctypes.c_ubyte),
        ("service_code_list", ctypes.POINTER(ctypes.c_ubyte)),
        ("number_of_blocks", ctypes.c_ubyte),
        ("block_list", ctypes.POINTER(ctypes.c_ubyte)),
    ]


class OUTSTR_READ_BLOCK(ctypes.Structure):
    _fields_ = [
        ("status_flag_1", ctypes.POINTER(ctypes.c_ubyte)),
        ("status_flag_2", ctypes.POINTER(ctypes.c_ubyte)),
        ("result_number_of_blocks", ctypes.POINTER(ctypes.c_ubyte)),
        ("block_data", ctypes.POINTER(ctypes.c_ubyte)),
    ]


DEVICE_TYPES = {
    0x03: "精算機",
    0x04: "携帯端末",
    0x05: "車載端末",
    0x07: "券売機",
    0x08: "券売機",
    0x09: "入金機(チャージ)",
    0x12: "券売機",
    0x14: "券売機等",
    0x15: "券売機等",
    0x16: "改札機",
    0x17: "簡易改札機",
    0x18: "窓口端末",
    0x19: "窓口端末",
    0x1A: "改札端末",
    0x1B: "携帯電話",
    0x1C: "乗継精算機",
    0x1D: "連絡改札機",
    0x1F: "簡易入金機",
    0x46: "VIEW ALTTE",
    0x48: "VIEW ALTTE",
    0xC7: "物販端末",
    0xC8: "自販機",
}

PROC_TYPES = {
    0x01: "運賃支払(改札出場)",
    0x02: "チャージ",
    0x03: "券購(磁気券購入)",
    0x04: "精算",
    0x05: "精算(入場精算)",
    0x06: "窓出(改札窓口処理)",
    0x07: "新規(新規発行)",
    0x08: "控除(窓口控除)",
    0x0D: "バス利用",
    0x0F: "バス利用",
    0x11: "再発行処理",
    0x13: "支払(新幹線利用)",
    0x14: "入A(オートチャージ)",
    0x15: "出A(オートチャージ)",
    0x1F: "入金(バスチャージ)",
    0x23: "券購(バス路面電車)",
    0x46: "物販",
    0x48: "特典(特典チャージ)",
    0x49: "入金(レジ入金)",
    0x4A: "物販取消",
    0x4B: "入物(入場物販)",
    0xC6: "物販(現金併用)",
    0xCB: "入物(入場現金併用)",
    0x84: "他社精算",
    0x85: "他社入場精算",
}


RETAIL_PROC_CODES = {0x46, 0x48, 0x49, 0x4A, 0x4B, 0xC6, 0xCB}
RETAIL_DEVICE_CODES = {0xC7, 0xC8}
BUS_PROC_CODES = {0x0D, 0x0F, 0x1F, 0x23}


@dataclass
class TransitHistoryEntry:
    block_index: int
    date_str: str
    device_code: int
    device_name: str
    proc_code: int
    proc_name: str
    in_line: int
    in_station: int
    out_line: int
    out_station: int
    balance: int
    seq: int
    region: int
    in_station_name: str = ""
    out_station_name: str = ""
    route_str: str = "-"
    delta: Optional[int] = None


@dataclass
class CardSummary:
    card_type: str
    system_code: int
    idm_hex: str
    pmm_hex: str
    balance: Optional[int]
    history: list[TransitHistoryEntry]


def mask_idm(idm_hex: str) -> str:
    """Mask middle 8 hex chars of a 16-char IDm for screenshots/sharing."""
    if len(idm_hex) != 16:
        return idm_hex
    return f"{idm_hex[:4]}XXXXXXXX{idm_hex[-4:]}"


def _default_station_csv() -> Path:
    return Path(__file__).resolve().parent / "StationCode.csv"


@functools.lru_cache(maxsize=2)
def _load_station_db(csv_path_str: str) -> dict[tuple[int, int, int], tuple[str, str, str]]:
    csv_path = Path(csv_path_str)
    if not csv_path.exists():
        return {}
    db: dict[tuple[int, int, int], tuple[str, str, str]] = {}
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        for row in reader:
            if len(row) < 6:
                continue
            try:
                area = int(row[0].strip(), 16)
                line = int(row[1].strip(), 16)
                station = int(row[2].strip(), 16)
            except ValueError:
                continue
            db[(area, line, station)] = (row[3].strip(), row[4].strip(), row[5].strip())
    return db


def lookup_station(region_bits: int, line_code: int, station_code: int) -> Optional[tuple[str, str, str]]:
    """Look up (company, line_name, station_name) from StationCode.csv."""
    if line_code == 0 and station_code == 0:
        return None
    db = _load_station_db(str(_default_station_csv()))
    hit = db.get((region_bits, line_code, station_code))
    if hit is not None:
        return hit
    if line_code < 0x80 and region_bits != 0:
        return db.get((0, line_code, station_code))
    return None


def _default_lib_dir() -> Path:
    return Path(__file__).resolve().parent / "extracted" / "groups" / "FeliCaLibrary_x64"


def _load_felica_dll(lib_dir: Path) -> ctypes.CDLL:
    plugins_dir = lib_dir / "plugins"
    os.environ["FELICA_PLUGINS"] = str(plugins_dir)
    ctypes.windll.kernel32.SetEnvironmentVariableW("FELICA_PLUGINS", str(plugins_dir))
    os.environ["PATH"] = f"{lib_dir};{os.environ.get('PATH', '')}"
    if hasattr(os, "add_dll_directory"):
        os.add_dll_directory(str(lib_dir))

    dll = ctypes.CDLL(str(lib_dir / "felica.dll"))
    dll.set_reader_writer_control_library.argtypes = [ctypes.c_char_p]
    dll.set_reader_writer_control_library.restype = ctypes.c_ubyte

    dll.initialize_library.argtypes = []
    dll.initialize_library.restype = ctypes.c_ubyte

    dll.dispose_library.argtypes = []
    dll.dispose_library.restype = ctypes.c_ubyte

    dll.open_reader_writer_auto.argtypes = []
    dll.open_reader_writer_auto.restype = ctypes.c_ubyte

    dll.close_reader_writer.argtypes = []
    dll.close_reader_writer.restype = ctypes.c_ubyte

    dll.get_last_error_type.argtypes = [ctypes.POINTER(ctypes.c_ulong)]
    dll.get_last_error_type.restype = ctypes.c_ubyte

    dll.polling_and_get_card_information.argtypes = [
        ctypes.POINTER(POLLING),
        ctypes.POINTER(ctypes.c_ubyte),
        ctypes.POINTER(CARD_INFO),
    ]
    dll.polling_and_get_card_information.restype = ctypes.c_ubyte

    dll.read_block_without_encryption.argtypes = [
        ctypes.POINTER(INSTR_READ_BLOCK),
        ctypes.POINTER(OUTSTR_READ_BLOCK),
    ]
    dll.read_block_without_encryption.restype = ctypes.c_ubyte
    return dll


def _parse_transit_block(block_index: int, b: bytes) -> TransitHistoryEntry:
    dev_code = b[0]
    proc_code = b[1]
    date_raw = (b[4] << 8) | b[5]
    year = 2000 + ((date_raw >> 9) & 0x7F)
    month = (date_raw >> 5) & 0x0F
    day = date_raw & 0x1F
    date_str = f"{year:04d}-{month:02d}-{day:02d}" if month and day else "----/--/--"

    in_line, in_station = b[6], b[7]
    out_line, out_station = b[8], b[9]
    balance = int.from_bytes(b[10:12], "little")
    seq = int.from_bytes(b[12:15], "big")
    region = b[15]

    in_station_name = ""
    out_station_name = ""
    if proc_code in RETAIL_PROC_CODES or dev_code in RETAIL_DEVICE_CODES:
        t_val = (in_line << 8) | in_station
        hh = (t_val >> 11) & 0x1F
        mm = (t_val >> 5) & 0x3F
        route_str = f"物販 ({hh:02d}:{mm:02d})" if hh < 24 and mm < 60 else "物販"
    elif proc_code in BUS_PROC_CODES or dev_code == 0x05:
        route_str = "バス"
    else:
        in_region = (region >> 6) & 0x03
        out_region = (region >> 4) & 0x03

        def resolve_name(reg: int, line: int, st: int) -> str:
            if line == 0 and st == 0:
                return ""
            info = lookup_station(reg, line, st)
            return info[2] if info is not None else f"0x{line:02X}-{st:02X}"

        in_station_name = resolve_name(in_region, in_line, in_station)
        out_station_name = resolve_name(out_region, out_line, out_station)
        if in_station_name and out_station_name:
            route_str = in_station_name if in_station_name == out_station_name else f"{in_station_name} → {out_station_name}"
        elif in_station_name:
            route_str = in_station_name
        elif out_station_name:
            route_str = out_station_name
        else:
            route_str = "-"

    return TransitHistoryEntry(
        block_index=block_index,
        date_str=date_str,
        device_code=dev_code,
        device_name=DEVICE_TYPES.get(dev_code, f"端末(0x{dev_code:02X})"),
        proc_code=proc_code,
        proc_name=PROC_TYPES.get(proc_code, f"処理(0x{proc_code:02X})"),
        in_line=in_line,
        in_station=in_station,
        out_line=out_line,
        out_station=out_station,
        balance=balance,
        seq=seq,
        region=region,
        in_station_name=in_station_name,
        out_station_name=out_station_name,
        route_str=route_str,
    )


class FeliCaReader:
    """Context-managed wrapper around extracted 64-bit felica.dll."""

    def __init__(self, lib_dir: Optional[Path] = None) -> None:
        self.lib_dir = lib_dir or _default_lib_dir()
        self._dll: Optional[ctypes.CDLL] = None
        self._initialized = False
        self._opened = False

    def __enter__(self) -> FeliCaReader:
        self.open()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def last_error(self) -> int:
        if not self._dll:
            return 0
        err = ctypes.c_ulong(0)
        self._dll.get_last_error_type(ctypes.byref(err))
        return int(err.value)

    def open(self) -> None:
        if self._dll is None:
            self._dll = _load_felica_dll(self.lib_dir)

        if not self._initialized:
            rw_path = str(self.lib_dir / "rw.dll").encode("cp932")
            if not self._dll.set_reader_writer_control_library(rw_path):
                raise RuntimeError(f"set_reader_writer_control_library failed (err={self.last_error()})")
            if not self._dll.initialize_library():
                raise RuntimeError(f"initialize_library failed (err={self.last_error()})")
            self._initialized = True

        if not self._opened:
            if not self._dll.open_reader_writer_auto():
                err = self.last_error()
                self.close()
                raise RuntimeError(f"open_reader_writer_auto failed (err={err})")
            self._opened = True

    def close(self) -> None:
        if self._dll is None:
            return
        if self._opened:
            try:
                self._dll.close_reader_writer()
            finally:
                self._opened = False
        if self._initialized:
            try:
                self._dll.dispose_library()
            finally:
                self._initialized = False

    def poll(self, system_code: int = SYSTEM_CODE_ANY) -> Optional[tuple[bytes, bytes]]:
        if not self._opened or self._dll is None:
            raise RuntimeError("Reader/writer is not open")

        sc_arr = (ctypes.c_ubyte * 2)((system_code >> 8) & 0xFF, system_code & 0xFF)
        polling = POLLING(
            system_code=ctypes.cast(sc_arr, ctypes.POINTER(ctypes.c_ubyte)),
            time_slot=0x00,
        )
        num_cards = ctypes.c_ubyte(0)
        idm_arr = (ctypes.c_ubyte * 8)()
        pmm_arr = (ctypes.c_ubyte * 8)()
        card_info = CARD_INFO(
            card_idm=ctypes.cast(idm_arr, ctypes.POINTER(ctypes.c_ubyte)),
            card_pmm=ctypes.cast(pmm_arr, ctypes.POINTER(ctypes.c_ubyte)),
        )
        ok = self._dll.polling_and_get_card_information(
            ctypes.byref(polling),
            ctypes.byref(num_cards),
            ctypes.byref(card_info),
        )
        if ok and num_cards.value > 0:
            return bytes(idm_arr), bytes(pmm_arr)
        return None

    def _read_chunk(self, idm: bytes, service_code: int, block_indices: list[int]) -> Optional[list[bytes]]:
        if not self._opened or self._dll is None:
            raise RuntimeError("Reader/writer is not open")

        idm_arr = (ctypes.c_ubyte * 8)(*idm)
        svc_arr = (ctypes.c_ubyte * 2)(service_code & 0xFF, (service_code >> 8) & 0xFF)

        blk_bytes: list[int] = []
        for idx in block_indices:
            blk_bytes.extend((0x80, idx & 0xFF))
        blk_arr = (ctypes.c_ubyte * len(blk_bytes))(*blk_bytes)

        irb = INSTR_READ_BLOCK(
            card_idm=ctypes.cast(idm_arr, ctypes.POINTER(ctypes.c_ubyte)),
            number_of_services=1,
            service_code_list=ctypes.cast(svc_arr, ctypes.POINTER(ctypes.c_ubyte)),
            number_of_blocks=len(block_indices),
            block_list=ctypes.cast(blk_arr, ctypes.POINTER(ctypes.c_ubyte)),
        )

        st1 = ctypes.c_ubyte(0)
        st2 = ctypes.c_ubyte(0)
        res_blocks = ctypes.c_ubyte(0)
        data_buf = (ctypes.c_ubyte * (16 * len(block_indices)))()
        orb = OUTSTR_READ_BLOCK(
            status_flag_1=ctypes.pointer(st1),
            status_flag_2=ctypes.pointer(st2),
            result_number_of_blocks=ctypes.pointer(res_blocks),
            block_data=ctypes.cast(data_buf, ctypes.POINTER(ctypes.c_ubyte)),
        )

        ok = self._dll.read_block_without_encryption(ctypes.byref(irb), ctypes.byref(orb))
        if not ok or st1.value != 0x00 or st2.value != 0x00:
            return None

        count = min(int(res_blocks.value), len(block_indices))
        raw = bytes(data_buf)
        return [raw[i * 16 : (i + 1) * 16] for i in range(count)]

    def read_blocks(self, idm: bytes, service_code: int, block_indices: list[int]) -> list[bytes]:
        blocks: list[bytes] = []
        for start in range(0, len(block_indices), 4):
            chunk_indices = block_indices[start : start + 4]
            res = self._read_chunk(idm, service_code, chunk_indices)
            if res is None:
                # Fall back to single-block reads so partial history still succeeds
                for single in chunk_indices:
                    one = self._read_chunk(idm, service_code, [single])
                    if not one or one[0] == b"\x00" * 16:
                        return blocks
                    blocks.append(one[0])
                continue
            for blk in res:
                if blk == b"\x00" * 16:
                    return blocks
                blocks.append(blk)
        return blocks

    def read_card_summary(self) -> Optional[CardSummary]:
        hit = self.poll(SYSTEM_CODE_TRANSIT)
        if hit is not None:
            idm, pmm = hit
            raw_blocks = self.read_blocks(idm, SERVICE_TRANSIT_HISTORY, list(range(20)))
            history = [_parse_transit_block(i, blk) for i, blk in enumerate(raw_blocks)]
            for i in range(len(history) - 1):
                history[i].delta = history[i].balance - history[i + 1].balance
            balance = history[0].balance if history else None
            return CardSummary(
                card_type="交通系IC (Suica等)",
                system_code=SYSTEM_CODE_TRANSIT,
                idm_hex=idm.hex().upper(),
                pmm_hex=pmm.hex().upper(),
                balance=balance,
                history=history,
            )

        hit_any = self.poll(SYSTEM_CODE_ANY)
        if hit_any is not None:
            idm, pmm = hit_any
            return CardSummary(
                card_type="FeliCa カード",
                system_code=SYSTEM_CODE_ANY,
                idm_hex=idm.hex().upper(),
                pmm_hex=pmm.hex().upper(),
                balance=None,
                history=[],
            )
        return None
