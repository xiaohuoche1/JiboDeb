#!/usr/bin/env python3
"""
fix_macho.py —— 修 swiftc/lld 产物里 chained fixups 与 exports trie 重叠的问题

## 为什么需要这一步

`ld64.lld`（swiftc 在 CI 上走的后端）有个硬伤：

  · fixups header 实际写在 `__LINKEDIT` 起点
  · 但 `LC_DYLD_CHAINED_FIXUPS.dataoff` 指向 `起点 + N`（N 不固定，实测 128/184/240/536）
  · 而 `LC_DYLD_EXPORTS_TRIE.dataoff` 正好指向起点

所以：
  · dyld 读 exports trie → 拿到的是 fixups 二进制 → 解析失败
  · 把 dataoff 改回起点后 → 与 exports trie 重叠 → 还是失败

**必须删掉其中一个。** 主程序不需要导出符号表，所以删 `EXPORTS_TRIE`。

## 修法（顺序很重要）

1. 校验 fixups header（version 必须为 0）→ 若不对，在 `__LINKEDIT` 里扫真 header
2. **先删 `LC_DYLD_EXPORTS_TRIE`**（真删 + 命令前移 + sizeofcmds 减少）
3. 再把 `FIXUPS.dataoff` 指到真 header，并算出数据长度
4. 删畸形的 `LC_DYLD_INFO_ONLY`（偏移越界时）
5. 补 `LC_MAIN`（lld 不生成；entryoff 从符号表 `_main` 算）

**绝不移动文件内容**，只改 header 区 —— 这样 SYMTAB 的绝对偏移不受影响。

用法：
    python3 tools/fix_macho.py <Mach-O>
    python3 tools/fix_macho.py --check <Mach-O>
"""

import struct
import sys

LC_SEGMENT_64 = 0x19
LC_SYMTAB = 0x2
LC_MAIN = 0x80000022
LC_DYLD_INFO_ONLY = 0x80000028
LC_DYLD_CHAINED_FIXUPS = 0x80000033
LC_DYLD_EXPORTS_TRIE = 0x80000034
LC_CODE_SIGNATURE = 0x1D


def cmds(d):
    n = struct.unpack("<I", d[16:20])[0]
    off = 32
    out = []
    for _ in range(n):
        c, s = struct.unpack("<II", d[off:off + 8])
        out.append((c, s, off))
        off += s
    return out


def segments(d):
    segs = {}
    for c, s, o in cmds(d):
        if c == LC_SEGMENT_64:
            nm = d[o + 8:o + 24].split(b"\0")[0].decode()
            vm, vs, fo, fs = struct.unpack("<QQQQ", d[o + 24:o + 56])
            segs[nm] = dict(vm=vm, vs=vs, fo=fo, fs=fs, hdr=o)
    return segs


def find_fixups_cmd(d):
    for c, s, o in cmds(d):
        if c == LC_DYLD_CHAINED_FIXUPS:
            return o
    return None


def fixups_data(d, hdr_off):
    do, ds = struct.unpack("<II", d[hdr_off + 8:hdr_off + 16])
    return do, ds


def is_valid_fixups_header(d, at):
    """判断 at 处是不是合法的 chained fixups header"""
    if at + 28 > len(d):
        return None
    v, st, im, sy, ic, fmt, syf = struct.unpack("<IIIIIII", d[at:at + 28])
    if v != 0:
        return None
    if not (0 < st < 0x100000):
        return None
    if not (0 < im < 0x100000):
        return None
    if not (0 < sy < 0x100000):
        return None
    if ic > 100000:
        return None
    if fmt > 8 or syf > 8:
        return None
    return dict(at=at, starts=st, imports=im, symbols=sy, count=ic, fmt=fmt)


def scan_fixups_header(d, le_start, le_end):
    """在 __LINKEDIT 里扫真正的 fixups header"""
    for at in range(le_start, min(le_start + 8192, le_end - 28)):
        h = is_valid_fixups_header(d, at)
        if h:
            return h
    return None


def fixups_length(d, h):
    """算 fixups 数据总长（header + starts + imports + symbols 字符串）"""
    maxname = 0
    for k in range(h["count"]):
        p = h["at"] + h["imports"] + k * 4
        if p + 4 > len(d):
            break
        e = struct.unpack("<I", d[p:p + 4])[0]
        maxname = max(maxname, (e >> 9) & 0x7FFFFF)
    q = h["at"] + h["symbols"] + maxname
    while q < len(d) and d[q] != 0:
        q += 1
    return q - h["at"]


def drop_cmd(d, cmd_type):
    """真正删除一条 load command：后面的命令前移，sizeofcmds 同步减少。
    不移动任何文件内容，所以绝对偏移不受影响。"""
    all_cmds = cmds(d)
    keep = [x for x in all_cmds if x[0] != cmd_type]
    if len(keep) == len(all_cmds):
        return False
    lc_start = 32
    old_sz = struct.unpack("<I", d[20:24])[0]
    lc_end = lc_start + old_sz

    buf = b"".join(bytes(d[o:o + s]) for c, s, o in keep)
    d[lc_start:lc_start + len(buf)] = buf
    for i in range(lc_start + len(buf), lc_end):
        d[i] = 0

    struct.pack_into("<I", d, 16, len(keep))
    struct.pack_into("<I", d, 20, len(buf))
    return True


def append_cmd(d, raw):
    sz = struct.unpack("<I", d[20:24])[0]
    lc_end = 32 + sz
    segs = segments(d)
    data_start = min((s["fo"] for s in segs.values() if s["fo"] > 0), default=lc_end)
    if lc_end + len(raw) > data_start:
        raise SystemExit("[x] header 空隙不足：需要 %d，可用 %d"
                         % (len(raw), data_start - lc_end))
    d[lc_end:lc_end + len(raw)] = raw
    struct.pack_into("<I", d, 16, struct.unpack("<I", d[16:20])[0] + 1)
    struct.pack_into("<I", d, 20, sz + len(raw))


def main_entryoff(d):
    segs = segments(d)
    text = segs.get("__TEXT")
    if not text:
        return None
    st = None
    for c, s, o in cmds(d):
        if c == LC_SYMTAB:
            st = struct.unpack("<IIII", d[o + 8:o + 24])
    if not st:
        return None
    symoff, nsyms, stroff, _ = st
    for k in range(nsyms):
        p = symoff + k * 16
        if p + 16 > len(d):
            break
        strx, typ, sect, desc, val = struct.unpack("<IBBHQ", d[p:p + 16])
        name = d[stroff + strx:].split(b"\0")[0].decode(errors="replace")
        if name == "_main":
            return val - text["vm"] + text["fo"]
    return None


def fix(data, verbose=True):
    d = bytearray(data)
    segs = segments(d)
    le = segs.get("__LINKEDIT")
    if not le:
        raise SystemExit("[x] 没有 __LINKEDIT 段")
    le_start, le_end = le["fo"], le["fo"] + le["fs"]

    changed = False

    # ---- 1. 找 FIXUPS 命令，判断其 dataoff 是否有效 ----
    fx_off = find_fixups_cmd(d)
    real_header = None
    if fx_off is not None:
        dataoff, datasize = fixups_data(d, fx_off)
        if verbose:
            print("[i] FIXUPS dataoff=%d datasize=%d" % (dataoff, datasize))
        h = is_valid_fixups_header(d, dataoff)
        if h is None:
            if verbose:
                print("[!] dataoff=%d 处不是合法 fixups header" % dataoff)
            real_header = scan_fixups_header(d, le_start, le_end)
            if real_header and verbose:
                print("[+] 在 __LINKEDIT 起点附近找到真 header：offset=%d count=%d fmt=%d"
                      % (real_header["at"], real_header["count"], real_header["fmt"]))
        else:
            real_header = h

    # ---- 2. 先删 EXPORTS_TRIE（无论它是否已重叠）----
    has_exports = any(c == LC_DYLD_EXPORTS_TRIE for c, s, o in cmds(d))
    if has_exports:
        if real_header is not None:
            if verbose:
                print("[!] 删除 LC_DYLD_EXPORTS_TRIE —— 主程序不需要导出符号表，"
                      "留着会与 fixups 抢 __LINKEDIT 起点")
            drop_cmd(d, LC_DYLD_EXPORTS_TRIE)
            changed = True
        else:
            if verbose:
                print("[i] 保留 EXPORTS_TRIE（没有 fixups 需要抢位）")

    # ---- 3. 把 FIXUPS 指到真 header ----
    if real_header is not None:
        fx_off = find_fixups_cmd(d)     # 删命令后位置可能变了，重新找
        if fx_off is not None:
            length = fixups_length(d, real_header)
            struct.pack_into("<I", d, fx_off + 8, real_header["at"])
            struct.pack_into("<I", d, fx_off + 12, length)
            changed = True
            if verbose:
                print("[+] FIXUPS → off=%d size=%d（version=0，%d 条 import）"
                      % (real_header["at"], length, real_header["count"]))

    # ---- 4. 删畸形的 DYLD_INFO_ONLY ----
    di = next((x for x in cmds(d) if x[0] == LC_DYLD_INFO_ONLY), None)
    if di:
        c, s, o = di
        v = struct.unpack("<IIIIIIIIII", d[o + 8:o + 48])
        bad = []
        for k, nm in ((0, "rebase"), (2, "bind"), (4, "lazy"), (8, "export")):
            o2, sz2 = v[k], v[k + 1]
            if sz2 and o2 + sz2 > len(d):
                bad.append("%s(off=%d,size=%d)" % (nm, o2, sz2))
        if bad:
            drop_cmd(d, LC_DYLD_INFO_ONLY)
            changed = True
            if verbose:
                print("[!] LC_DYLD_INFO_ONLY 偏移越界（%s），已删除" % ", ".join(bad))

    # ---- 5. 补 LC_MAIN ----
    if not any(c == LC_MAIN for c, s, o in cmds(d)):
        eo = main_entryoff(d)
        if eo is None:
            if verbose:
                print("[i] 找不到 _main 符号，跳过 LC_MAIN（部分产物本来就不需要）")
        else:
            append_cmd(d, struct.pack("<IIQQ", LC_MAIN, 24, eo, 0))
            changed = True
            if verbose:
                print("[+] 补上 LC_MAIN entryoff=%#x" % eo)

    return bytes(d), changed


def verify(d):
    """返回 (ok, 说明)"""
    problems = []
    info = {}
    for c, s, o in cmds(d):
        if c == LC_DYLD_CHAINED_FIXUPS:
            info["fixups"] = struct.unpack("<II", d[o + 8:o + 16])
        elif c == LC_DYLD_EXPORTS_TRIE:
            info["exports"] = struct.unpack("<II", d[o + 8:o + 16])
        elif c == LC_DYLD_INFO_ONLY:
            info["dyldinfo"] = struct.unpack("<IIIIIIIIII", d[o + 8:o + 48])
        elif c == LC_MAIN:
            info["main"] = struct.unpack("<Q", d[o + 8:o + 16])[0]
        elif c == LC_SYMTAB:
            info["symtab"] = struct.unpack("<IIII", d[o + 8:o + 24])

    if "fixups" in info and "exports" in info:
        f, e = info["fixups"], info["exports"]
        if f[0] < e[0] + e[1] and e[0] < f[0] + f[1]:
            problems.append("FIXUPS[%d,%d) 与 EXPORTS[%d,%d) 重叠"
                            % (f[0], f[0]+f[1], e[0], e[0]+e[1]))

    if "fixups" in info:
        do, ds = info["fixups"]
        if do + ds > len(d):
            problems.append("FIXUPS 越界 %d+%d > %d" % (do, ds, len(d)))
        elif ds >= 28:
            v = struct.unpack("<I", d[do:do+4])[0]
            if v != 0:
                problems.append("FIXUPS version=%d（应为 0）" % v)

    if "dyldinfo" in info:
        v = info["dyldinfo"]
        for k, nm in ((0, "rebase"), (2, "bind"), (4, "lazy"), (8, "export")):
            if v[k+1] and v[k] + v[k+1] > len(d):
                problems.append("DYLD_INFO.%s 越界 %d+%d" % (nm, v[k], v[k+1]))

    if "symtab" in info:
        so, ns, sto, sts = info["symtab"]
        if so + ns*16 > len(d):
            problems.append("SYMTAB.syms 越界 %d+%d" % (so, ns*16))
        if sto + sts > len(d):
            problems.append("SYMTAB.strs 越界 %d+%d" % (sto, sts))

    if not info.get("main"):
        problems.append("缺 LC_MAIN")

    return (len(problems) == 0, problems, info)


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    path = sys.argv[-1]
    data = open(path, "rb").read()
    if data[:4] != struct.pack("<I", 0xFEEDFACF):
        print("[x] 不是 64 位 Mach-O")
        return 1

    if "--check" in sys.argv:
        ok, problems, info = verify(data)
        print("现状:", info)
        if problems:
            for p in problems:
                print("  !!", p)
        else:
            print("  OK")
        return 0 if ok else 1

    out, changed = fix(data)
    open(path, "wb").write(out)

    ok, problems, info = verify(out)
    print("=" * 50)
    if ok:
        print("[✓] 修复后结构完全合法")
        print("     FIXUPS=%s" % (info.get("fixups"),))
        print("     LC_MAIN=%#x" % info["main"])
        print("     SYMTAB=%s" % (info.get("symtab"),))
        return 0
    else:
        print("[x] 修复后仍有问题：")
        for p in problems:
            print("    -", p)
        return 1


if __name__ == "__main__":
    sys.exit(main())