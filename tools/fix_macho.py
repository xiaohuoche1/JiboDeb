#!/usr/bin/env python3
"""
fix_macho.py —— 修 swiftc/lld 产物里 chained fixups 与 exports trie 重叠的问题

## 为什么需要这一步

`ld64.lld`（swiftc 在 Linux/CI 上走的后端）会把 `LC_DYLD_CHAINED_FIXUPS` 和
`LC_DYLD_EXPORTS_TRIE` 两条命令的 dataoff 指向 `__LINKEDIT` 的同一个位置。
两份数据互相覆盖：

  · dyld 读 exports trie → 拿到的是 fixups 二进制 → 解析失败
  · dyld 读 chained fixups → 拿到的是 exports trie

两边都越界 → 进程被 kill → 用户看到「闪退」。

**Apple 自己的 ld64 不会这样**，所以真机 SDK 编译的 App（比如 JiboCleaner）没这个问题。
但只要用到 lld，就必须事后修。

## 修法

1. 校验 fixups header（version 必须是 0），找到真正的数据
2. **真正删除** `LC_DYLD_EXPORTS_TRIE`（主程序不需要导出符号表），
   把后面所有 load command 前移，`sizeofcmds` 同步减少
3. `SYMTAB` 的 symoff / stroff 是**文件绝对偏移**，删命令不影响它们 —— 保持原值
4. 若 `LC_DYLD_INFO_ONLY` 的偏移越界（lld 也会写错），一并删除
5. `LC_MAIN` 缺失则补上（entryoff 从符号表 `_main` 算）

**绝不移动文件内容**，只改 header 区。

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


def check(data):
    d = bytearray(data)
    info = {}
    for c, s, o in cmds(d):
        if c == LC_DYLD_CHAINED_FIXUPS:
            info["fixups"] = struct.unpack("<II", d[o + 8:o + 16]) + (o,)
        if c == LC_DYLD_EXPORTS_TRIE:
            info["exports"] = struct.unpack("<II", d[o + 8:o + 16]) + (o,)
        if c == LC_DYLD_INFO_ONLY:
            info["dyldinfo"] = struct.unpack("<IIIIIIIIII", d[o + 8:o + 48]) + (o,)
        if c == LC_MAIN:
            info["main"] = struct.unpack("<Q", d[o + 8:o + 16])[0]
    return info


def main_entryoff(d):
    """从符号表找 _main，算相对 __TEXT 文件起点的 entryoff"""
    segs = segments(d)
    text = segs.get("__TEXT")
    if not text:
        return None
    st = None
    for c, s, o in cmds(d):
        if c == LC_SYMTAB:
            symoff, nsyms, stroff, _ = struct.unpack("<IIII", d[o + 8:o + 24])
            st = (symoff, nsyms, stroff)
    if not st:
        return None
    symoff, nsyms, stroff = st
    for k in range(nsyms):
        p = symoff + k * 16
        if p + 16 > len(d):
            break
        strx, typ, sect, desc, val = struct.unpack("<IBBHQ", d[p:p + 16])
        name = d[stroff + strx:].split(b"\0")[0].decode(errors="replace")
        if name == "_main":
            return val - text["vm"] + text["fo"]
    return None


def drop_cmd(d, cmd_type):
    """真正删除一条 load command：后面的命令前移，sizeofcmds 同步减少。
    不移动任何文件内容，所以 SYMTAB 等绝对偏移不受影响。"""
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
    """往 header 空隙里塞一条命令（不移动内容）"""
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


def fix(data, verbose=True):
    d = bytearray(data)

    # ---- 1. 读现状 ----
    info = check(d)
    fixups = info.get("fixups")
    exports = info.get("exports")
    dyldinfo = info.get("dyldinfo")
    has_main = "main" in info

    if verbose:
        print("[i] 原始 load command：")
        if fixups:
            print("    FIXUPS   off=%d size=%d" % (fixups[0], fixups[1]))
        if exports:
            print("    EXPORTS  off=%d size=%d" % (exports[0], exports[1]))
        if dyldinfo:
            v = dyldinfo
            print("    DYLD_INFO rebase=(%d,%d) bind=(%d,%d) lazy=(%d,%d) export=(%d,%d)"
                  % (v[0], v[1], v[2], v[3], v[4], v[5], v[8], v[9]))
        print("    LC_MAIN  %s" % ("entryoff=%#x" % info["main"] if has_main else "缺失"))

    changed = False

    # ---- 2. fixups 与 exports 重叠 → 删 exports ----
    if fixups and exports and fixups[0] == exports[0]:
        if verbose:
            print("[!] FIXUPS 与 EXPORTS_TRIE 指向同一偏移 %d —— 这正是闪退原因" % fixups[0])
        drop_cmd(d, LC_DYLD_EXPORTS_TRIE)
        changed = True
        if verbose:
            print("[+] 已删除 LC_DYLD_EXPORTS_TRIE（主程序不需要导出符号表）")

    # ---- 3. 校验 fixups header 是否合法 ----
    info2 = check(d)
    fixups = info2.get("fixups")
    if fixups:
        off, size = fixups[0], fixups[1]
        if size >= 28 and off + 28 <= len(d):
            version = struct.unpack("<I", d[off:off + 4])[0]
            count = struct.unpack("<I", d[off + 16:off + 20])[0]
            if version != 0:
                if verbose:
                    print("[!] FIXUPS 指向的 offset %d 处 version=%d（应为 0），"
                          "说明数据不是 fixups header" % (off, version))
                    # 在 __LINKEDIT 里找真正的 header
                    segs = segments(d)
                    le = segs.get("__LINKEDIT")
                    if le:
                        start = le["fo"]
                        end = le["fo"] + le["fs"]
                        for at in range(start, min(start + 8192, end - 28)):
                            v = struct.unpack("<I", d[at:at + 4])[0]
                            if v != 0:
                                continue
                            st, im, sy, ic, fmt, syf = struct.unpack("<IIIIII", d[at + 4:at + 28])
                            if 0 < st < 0x100000 and 0 < im < 0x100000 \
                               and 0 < sy < 0x100000 and ic < 100000 and fmt <= 8 and syf <= 8:
                                o = fixups[2]
                                struct.pack_into("<I", d, o + 8, at)
                                # 算数据长度
                                maxn = 0
                                for k in range(ic):
                                    p = at + im + k * 4
                                    if p + 4 > len(d):
                                        break
                                    e = struct.unpack("<I", d[p:p + 4])[0]
                                    maxn = max(maxn, (e >> 9) & 0x7FFFFF)
                                q = at + sy + maxn
                                while q < end and d[q] != 0:
                                    q += 1
                                struct.pack_into("<I", d, o + 12, q - at)
                                changed = True
                                if verbose:
                                    print("[+] 找到真正的 fixups header 在 %d（count=%d fmt=%d），"
                                          "已改指过去，长度 %d" % (at, ic, fmt, q - at))
                                break
            else:
                if verbose:
                    print("[i] FIXUPS header 合法：off=%d size=%d version=0 imports=%d"
                          % (off, size, count))

    # ---- 4. 畸形的 DYLD_INFO_ONLY（偏移越界）→ 删 ----
    info3 = check(d)
    dyldinfo = info3.get("dyldinfo")
    if dyldinfo:
        v = dyldinfo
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
    info4 = check(d)
    if "main" not in info4:
        eo = main_entryoff(d)
        if eo is None:
            if verbose:
                print("[i] 找不到 _main 符号，跳过 LC_MAIN")
        else:
            append_cmd(d, struct.pack("<IIQQ", LC_MAIN, 24, eo, 0))
            changed = True
            if verbose:
                print("[+] 补上 LC_MAIN entryoff=%#x" % eo)

    return bytes(d), changed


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
        info = check(data)
        print(info)
        return 0

    out, changed = fix(data)
    if changed:
        open(path, "wb").write(out)
        print("[+] 已写回 %s（%d 字节）" % (path, len(out)))
    else:
        print("[i] 无需修改")
    return 0


if __name__ == "__main__":
    sys.exit(main())