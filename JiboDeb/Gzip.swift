//
//  Gzip.swift
//  JiboDeb
//
//  用系统 zlib 做 gzip 压缩。iOS 自带 libz，直接 link 即可。
//

import Foundation
import zlib

enum Gzip {

    /// gzip 压缩（带 gzip 头，mtime=0 保证确定性）
    static func compress(_ data: Data, level: Int32 = 9) -> Data? {
        guard !data.isEmpty else { return nil }

        var stream = z_stream()
        // 15 + 16 = gzip wrapper
        guard deflateInit2_(&stream, level, Z_DEFLATED, 15 + 16, 8,
                            Z_DEFAULT_STRATEGY,
                            ZLIB_VERSION,
                            Int32(MemoryLayout<z_stream>.size)) == Z_OK else {
            return nil
        }
        defer { deflateEnd(&stream) }

        var out = Data()
        let chunkSize = 262_144
        var outBuf = [UInt8](repeating: 0, count: chunkSize)

        return data.withUnsafeBytes { (raw: UnsafeRawBufferPointer) -> Data? in
            let src = raw.bindMemory(to: UInt8.self)
            stream.next_in = UnsafeMutablePointer(mutating: src.baseAddress)
            stream.avail_in = uInt(data.count)

            repeat {
                let rc: Int32 = outBuf.withUnsafeMutableBufferPointer { buf -> Int32 in
                    stream.next_out = buf.baseAddress
                    stream.avail_out = uInt(chunkSize)
                    return deflate(&stream, Z_FINISH)
                }
                if rc != Z_OK && rc != Z_STREAM_END { return nil }
                let produced = chunkSize - Int(stream.avail_out)
                if produced > 0 {
                    out.append(contentsOf: outBuf[0..<produced])
                }
                if rc == Z_STREAM_END { break }
            } while true

            return out
        }
    }
}