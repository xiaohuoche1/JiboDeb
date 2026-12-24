//
//  Gzip.swift
//  JiboDeb
//
//  用系统 zlib 做 gzip 压缩。iOS 自带 libz，CI 里加 -lz 即可。
//
//  注意：不要用 data.withUnsafeBytes { ... } 把指针存进 z_stream 再在闭包外使用 ——
//  指针只在闭包体内有效。这里所有 deflate 调用都在同一个闭包内完成。
//

import Foundation
import zlib

enum Gzip {

    /// gzip 压缩（带 gzip wrapper）
    static func compress(_ data: Data, level: Int32 = 9) -> Data? {
        guard !data.isEmpty else { return nil }

        var stream = z_stream()
        // 15 + 16 = gzip wrapper
        let initRC = deflateInit2_(&stream, level, Z_DEFLATED, 15 + 16, 8,
                                   Z_DEFAULT_STRATEGY,
                                   ZLIB_VERSION,
                                   Int32(MemoryLayout<z_stream>.size))
        guard initRC == Z_OK else { return nil }

        var out = Data()
        let chunkSize = 262_144

        // 所有对 stream 的读写都在这里完成，离开闭包后不再碰指针
        let ok: Bool = data.withUnsafeBytes { (raw: UnsafeRawBufferPointer) -> Bool in
            guard let base = raw.baseAddress else { return false }
            stream.next_in = UnsafeMutablePointer<Bytef>(mutating: base.assumingMemoryBound(to: Bytef.self))
            stream.avail_in = uInt(data.count)

            var buffer = [UInt8](repeating: 0, count: chunkSize)
            while true {
                let produced: Int = buffer.withUnsafeMutableBufferPointer { bp -> Int in
                    stream.next_out = bp.baseAddress
                    stream.avail_out = uInt(chunkSize)
                    let rc = deflate(&stream, Z_FINISH)
                    if rc != Z_OK && rc != Z_STREAM_END { return -1 }
                    return chunkSize - Int(stream.avail_out)
                }
                if produced < 0 { return false }
                if produced > 0 {
                    out.append(contentsOf: buffer[0..<produced])
                }
                if stream.avail_out != 0 {   // Z_STREAM_END 时 avail_out 还有空间
                    break
                }
            }
            return true
        }

        deflateEnd(&stream)
        return ok ? out : nil
    }
}