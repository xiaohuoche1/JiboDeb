//
//  MD5.swift
//  JiboDeb
//
//  纯 Swift MD5。iOS 上 CC_MD5 被标记 deprecated 且要 import CommonCrypto，
//  自己实现一份更省事，也便于单测（算法逻辑已在本地用 Python 复刻验证过
//  RFC 1321 的 5 组标准向量）。
//

import Foundation

enum MD5File {

    /// 算文件的 MD5（流式读，不把整个文件读进内存）
    static func hash(path: String) -> String? {
        guard let fh = FileHandle(forReadingAtPath: path) else { return nil }
        defer { try? fh.close() }

        var ctx = MD5()
        while true {
            let chunk = fh.readData(ofLength: 262_144)
            if chunk.isEmpty { break }
            ctx.update(chunk)
        }
        return ctx.finalizeHex()
    }

    /// 算内存数据的 MD5
    static func hash(data: Data) -> String {
        var ctx = MD5()
        ctx.update(data)
        return ctx.finalizeHex()
    }
}

struct MD5 {

    private var h: [UInt32] = [0x67452301, 0xefcdab89, 0x98badcfe, 0x10325476]
    private var buffer = Data()
    private var total: UInt64 = 0
    private var cachedDigest = Data()
    private var finalized = false

    private static let K: [UInt32] = [
        0xd76aa478, 0xe8c7b756, 0x242070db, 0xc1bdceee, 0xf57c0faf, 0x4787c62a, 0xa8304613, 0xfd469501,
        0x698098d8, 0x8b44f7af, 0xffff5bb1, 0x895cd7be, 0x6b901122, 0xfd987193, 0xa679438e, 0x49b40821,
        0xf61e2562, 0xc040b340, 0x265e5a51, 0xe9b6c7aa, 0xd62f105d, 0x02441453, 0xd8a1e681, 0xe7d3fbc8,
        0x21e1cde6, 0xc33707d6, 0xf4d50d87, 0x455a14ed, 0xa9e3e905, 0xfcefa3f8, 0x676f02d9, 0x8d2a4c8a,
        0xfffa3942, 0x8771f681, 0x6d9d6122, 0xfde5380c, 0xa4beea44, 0x4bdecfa9, 0xf6bb4b60, 0xbebfbc70,
        0x289b7ec6, 0xeaa127fa, 0xd4ef3085, 0x04881d05, 0xd9d4d039, 0xe6db99e5, 0x1fa27cf8, 0xc4ac5665,
        0xf4292244, 0x432aff97, 0xab9423a7, 0xfc93a039, 0x655b59c3, 0x8f0ccc92, 0xffeff47d, 0x85845dd1,
        0x6fa87e4f, 0xfe2ce6e0, 0xa3014314, 0x4e0811a1, 0xf7537e82, 0xbd3af235, 0x2ad7d2bb, 0xeb86d391,
    ]

    private static let S: [UInt32] = [
        7, 12, 17, 22, 7, 12, 17, 22, 7, 12, 17, 22, 7, 12, 17, 22,
        5, 9, 14, 20, 5, 9, 14, 20, 5, 9, 14, 20, 5, 9, 14, 20,
        4, 11, 16, 23, 4, 11, 16, 23, 4, 11, 16, 23, 4, 11, 16, 23,
        6, 10, 15, 21, 6, 10, 15, 21, 6, 10, 15, 21, 6, 10, 15, 21,
    ]

    mutating func update(_ data: Data) {
        guard !finalized else { return }
        total &+= UInt64(data.count)
        buffer.append(data)
        let blockSize = 64
        while buffer.count >= blockSize {
            let block = Array(buffer.prefix(blockSize))
            process(block)
            buffer.removeFirst(blockSize)
        }
    }

    private mutating func process(_ block: [UInt8]) {
        var x = [UInt32](repeating: 0, count: 16)
        for i in 0..<16 {
            let o = i * 4
            x[i] = UInt32(block[o]) | (UInt32(block[o + 1]) << 8)
                 | (UInt32(block[o + 2]) << 16) | (UInt32(block[o + 3]) << 24)
        }

        var a = h[0], b = h[1], c = h[2], d = h[3]
        let M: UInt32 = 0xFFFFFFFF

        for i in 0..<64 {
            var f: UInt32
            var g: Int
            switch i {
            case 0..<16:
                f = (b & c) | (~b & d);  g = i
            case 16..<32:
                f = (d & b) | (~d & c);  g = (5 * i + 1) % 16
            case 32..<48:
                f = b ^ c ^ d;           g = (3 * i + 5) % 16
            default:
                f = c ^ (b | ~d);        g = (7 * i) % 16
            }
            let tmp = d
            d = c
            c = b
            let sum = (a &+ f &+ MD5.K[i] &+ x[g]) & M
            let s = MD5.S[i]
            let rotated = ((sum << s) | (sum >> (32 - s))) & M
            b = (b &+ rotated) & M
            a = tmp
        }

        h[0] = (h[0] &+ a) & M
        h[1] = (h[1] &+ b) & M
        h[2] = (h[2] &+ c) & M
        h[3] = (h[3] &+ d) & M
    }

    mutating func finalize() -> Data {
        // 幂等：重复调用返回同一结果，不会重复 padding
        if finalized { return cachedDigest }

        let bits = total &* 8
        buffer.append(0x80)
        while buffer.count % 64 != 56 { buffer.append(0) }
        for i in 0..<8 {
            buffer.append(UInt8((bits >> (UInt64(i) * 8)) & 0xff))
        }

        let arr = Array(buffer)
        var idx = 0
        while idx < arr.count {
            process(Array(arr[idx..<min(idx + 64, arr.count)]))
            idx += 64
        }

        var out = Data()
        for v in h {
            out.append(UInt8(v & 0xff))
            out.append(UInt8((v >> 8) & 0xff))
            out.append(UInt8((v >> 16) & 0xff))
            out.append(UInt8((v >> 24) & 0xff))
        }
        cachedDigest = out
        finalized = true
        return out
    }

    mutating func finalizeHex() -> String {
        finalize().map { String(format: "%02x", $0) }.joined()
    }
}