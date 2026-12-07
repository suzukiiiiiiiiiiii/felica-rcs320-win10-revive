"""Pure-Python extractor for InstallShield SFX + v23 ISc( CABs."""

import hashlib
import os
import re
import struct
import sys
import zlib
from pathlib import Path


def read_u16z(buf: bytes, offset: int) -> tuple[str, int]:
    end = offset
    while end + 1 < len(buf) and (buf[end] != 0 or buf[end + 1] != 0):
        end += 2
    return buf[offset:end].decode("utf-16le"), end + 2


def sanitize_component(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*]', "_", name).strip()


def extract_sfx_overlay(exe_path: Path, disk1_root: Path) -> None:
    data = exe_path.read_bytes()
    pos = 0x000E6000
    count = struct.unpack_from("<I", data, pos)[0]
    pos += 4
    print(f"[SFX] Extracting {count} Disk1 entries...")
    for _ in range(count):
        _name, pos = read_u16z(data, pos)
        rel_path, pos = read_u16z(data, pos)
        ver, pos = read_u16z(data, pos)
        size_str, pos = read_u16z(data, pos)
        size = int(size_str)
        payload = data[pos : pos + size]
        pos += size

        out_path = disk1_root.parent / rel_path
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(payload)
        print(f"  {rel_path} ({size} bytes, ver={ver})")


def parse_file_groups(hdr: bytes, cd_off: int) -> list[tuple[str, int, int]]:
    groups: list[tuple[str, int, int]] = []
    for off in range(0x3E, 0x274, 4):
        val = struct.unpack_from("<I", hdr, cd_off + off)[0]
        while val:
            name_off, desc_off, next_off = struct.unpack_from("<III", hdr, cd_off + val)
            name, _ = read_u16z(hdr, cd_off + name_off)
            fg_off = cd_off + desc_off
            first_file, last_file = struct.unpack_from("<II", hdr, fg_off + 0x16)
            groups.append((name, first_file, last_file))
            val = next_off
    groups.sort(key=lambda item: (item[1], item[2], item[0]))
    return groups


def decompress_is_zlib(buf: bytes) -> bytes:
    out = bytearray()
    pos = 0
    while pos < len(buf):
        (chunk_len,) = struct.unpack_from("<H", buf, pos)
        pos += 2
        if chunk_len == 0:
            continue
        chunk = buf[pos : pos + chunk_len]
        pos += chunk_len
        out.extend(zlib.decompress(chunk, -15))
    return bytes(out)


def extract_iscab(disk1_dir: Path, groups_out: Path) -> None:
    hdr = (disk1_dir / "data1.hdr").read_bytes()
    cabs = {
        1: (disk1_dir / "data1.cab").read_bytes(),
        2: (disk1_dir / "data2.cab").read_bytes(),
    }

    sig, ver, _vol, cd_off, _cd_sz = struct.unpack_from("<4sIIII", hdr, 0)
    assert sig == b"ISc(", f"Unexpected CAB signature: {sig!r}"
    ft_off = struct.unpack_from("<I", hdr, cd_off + 12)[0]
    dir_cnt = struct.unpack_from("<I", hdr, cd_off + 28)[0]
    file_cnt = struct.unpack_from("<I", hdr, cd_off + 40)[0]
    ft_abs = cd_off + ft_off

    dirs = []
    for i in range(dir_cnt):
        (doff,) = struct.unpack_from("<I", hdr, ft_abs + i * 4)
        dname, _ = read_u16z(hdr, ft_abs + doff)
        dirs.append(dname)

    groups = parse_file_groups(hdr, cd_off)
    print(f"[CAB] sig={sig.decode()} ver=0x{ver:x}, dirs={dir_cnt}, files={file_cnt}, groups={len(groups)}")

    index_to_group: dict[int, str] = {}
    for gname, first_f, last_f in groups:
        for idx in range(first_f, last_f + 1):
            index_to_group.setdefault(idx, gname)

    fd_base = ft_abs + dir_cnt * 4
    stride = 87

    extracted = 0
    md5_ok = 0
    md5_fail = 0
    skipped = 0

    for i in range(file_cnt):
        o = fd_base + i * stride
        flags, exp_sz, cmp_sz, data_off = struct.unpack_from("<HQQQ", hdr, o)
        md5_expected = hdr[o + 26 : o + 42]
        name_off, dir_idx = struct.unpack_from("<IH", hdr, o + 58)
        (vol,) = struct.unpack_from("<H", hdr, o + 85)
        fname, _ = read_u16z(hdr, ft_abs + name_off)
        dname = dirs[dir_idx] if dir_idx < len(dirs) else ""
        gname = sanitize_component(index_to_group.get(i, "ungrouped"))

        if flags & 0x08 or (exp_sz == 0 and cmp_sz == 0) or (flags == 0 and data_off == 0):
            skipped += 1
            continue

        cab = cabs.get(vol)
        if cab is None:
            print(f"  [WARN] Missing volume {vol} for [{i}] {gname}/{fname}")
            skipped += 1
            continue

        if flags & 0x04:
            raw = cab[data_off : data_off + cmp_sz]
            content = decompress_is_zlib(raw)
        else:
            content = cab[data_off : data_off + exp_sz]

        if len(content) != exp_sz:
            print(f"  [WARN] Size mismatch [{i}] {gname}/{fname}: got {len(content)} expected {exp_sz}")

        if md5_expected != b"\x00" * 16:
            if hashlib.md5(content).digest() == md5_expected:
                md5_ok += 1
            else:
                md5_fail += 1
                print(f"  [FAIL] MD5 mismatch [{i}] {gname}/{fname}")

        rel_dir = Path(*[sanitize_component(part) for part in dname.split("\\") if part])
        out_path = groups_out / gname / rel_dir / sanitize_component(fname)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(content)
        extracted += 1

    print(f"[DONE] extracted={extracted}, skipped={skipped}, md5_ok={md5_ok}, md5_fail={md5_fail}")
    if md5_fail:
        raise SystemExit(1)


def main() -> None:
    root = Path(__file__).resolve().parent
    exe_path = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else root / "NFCPortWithDriver.exe"
    if not exe_path.is_file():
        raise SystemExit(f"Installer not found: {exe_path}")
    extracted_root = root / "extracted"
    disk1_dir = extracted_root / "Disk1"
    groups_out = extracted_root / "groups"

    extract_sfx_overlay(exe_path, disk1_dir)
    extract_iscab(disk1_dir, groups_out)


if __name__ == "__main__":
    main()
