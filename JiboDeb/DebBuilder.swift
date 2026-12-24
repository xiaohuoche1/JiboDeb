//
//  DebBuilder.swift
//  JiboDeb
//
//  把已安装的插件反向打成 .deb —— 纯 Swift 实现，不依赖 dpkg-deb / ar / gzip。
//
//  为什么不用 dpkg-deb：
//    iOS 上 dpkg-deb 不一定在 PATH（rootless 尤其），而且它需要 ar 支持。
//    这里自己写 tar 头和 ar 头，行为完全确定。
//

import Foundation

// MARK: - 错误

enum DebError: LocalizedError {
    case noDatabase
    case packageNotFound(String)
    case notInstalled(String)
    case noFiles(String)
    case writeFailed(String)
    case invalidPackage(String)

    var errorDescription: String? {
        switch self {
        case .noDatabase:              return "找不到 dpkg 数据库"
        case .packageNotFound(let p):  return "数据库里没有 \(p)"
        case .notInstalled(let p):     return "\(p) 未安装（只剩 config-files 残留）"
        case .noFiles(let p):          return "\(p) 一个文件都抓不到"
        case .writeFailed(let s):      return "写入失败：\(s)"
        case .invalidPackage(let s):   return "包数据异常：\(s)"
        }
    }
}

// MARK: - dpkg 数据库

/// 一个已安装的包
struct InstalledPackage: Identifiable, Hashable {
    let id: String          // 包名
    let name: String        // Name 字段（中文名）
    let version: String
    let arch: String
    let installedSize: String
    let desc: String

    var displayName: String { name.isEmpty ? id : name }
}

/// dpkg 数据库访问
final class DpkgDatabase {

    /// jbroot 前缀（"" = 系统根，"/var/jb" = rootless）
    let root: String
    /// status 文件路径
    var statusPath: String { root + "/var/lib/dpkg/status" }
    /// info 目录
    var infoDir: String { root + "/var/lib/dpkg/info" }

    private var statusText: String = ""

    init(root: String) {
        self.root = root
    }

    /// 探测可用的 dpkg 根
    static func detect() -> DpkgDatabase? {
        let fm = FileManager.default
        var candidates: [String] = []

        // 用户覆盖
        if let ov = UserDefaults.standard.string(forKey: "JBDRootOverride"), !ov.isEmpty {
            candidates.append(ov)
        }
        candidates.append("/var/jb")
        candidates.append("")

        // 扫 .jbroot-*
        for base in ["/var/containers/Bundle/Application", "/var/jb"] {
            if let subs = try? fm.contentsOfDirectory(atPath: base) {
                for n in subs where n.hasPrefix(".jbroot-") {
                    candidates.append(base + "/" + n)
                }
            }
        }

        for c in candidates {
            if fm.fileExists(atPath: c + "/var/lib/dpkg/status") {
                let db = DpkgDatabase(root: c)
                db.load()
                return db
            }
        }
        return nil
    }

    /// 读 status 到内存
    func load() {
        statusText = (try? String(contentsOfFile: statusPath, encoding: .utf8)) ?? ""
    }

    /// 所有已安装包
    func installedPackages() -> [InstalledPackage] {
        if statusText.isEmpty { load() }
        var out: [InstalledPackage] = []
        for seg in statusText.components(separatedBy: "\n\n") {
            guard let pkg = Self.field("Package", in: seg) else { continue }
            guard let st = Self.field("Status", in: seg),
                  st.contains("install ok installed") else { continue }
            out.append(InstalledPackage(
                id: pkg,
                name: Self.field("Name", in: seg) ?? "",
                version: Self.field("Version", in: seg) ?? "0",
                arch: Self.field("Architecture", in: seg) ?? "all",
                installedSize: Self.field("Installed-Size", in: seg) ?? "",
                desc: Self.field("Description", in: seg) ?? ""
            ))
        }
        return out.sorted { $0.id < $1.id }
    }

    /// 某包的原始 status 段
    func statusBlock(_ pkg: String) -> String? {
        if statusText.isEmpty { load() }
        for seg in statusText.components(separatedBy: "\n\n") {
            if Self.field("Package", in: seg) == pkg { return seg }
        }
        return nil
    }

    /// 取单行字段（合并续行）
    static func field(_ key: String, in segment: String) -> String? {
        var result: String?
        var collecting = false
        for rawLine in segment.components(separatedBy: "\n") {
            let line = rawLine
            if line.hasPrefix(" ") || line.hasPrefix("\t") {
                if collecting, let prev = result {
                    let cont = line.trimmingCharacters(in: .whitespaces)
                    if !cont.isEmpty { result = prev + " " + cont }
                }
                continue
            }
            collecting = false
            guard let colon = line.firstIndex(of: ":") else { continue }
            let k = String(line[line.startIndex..<colon])
            guard k == key else { continue }
            var v = String(line[line.index(after: colon)...])
            while v.hasPrefix(" ") { v.removeFirst() }
            result = v
            collecting = true
        }
        return result
    }

    /// 把 status 段整理成 control 文本（剔掉 Status / Config-Version / Conffiles）
    func controlText(_ pkg: String) -> String? {
        guard let blk = statusBlock(pkg) else { return nil }
        var lines: [String] = []
        var skipping = false
        let skipTags = ["Status:", "Config-Version:", "Conffiles:"]
        for line in blk.components(separatedBy: "\n") {
            if !line.isEmpty && !line.hasPrefix(" ") && !line.hasPrefix("\t") {
                skipping = skipTags.contains { line.hasPrefix($0) }
            }
            if !skipping && !line.isEmpty { lines.append(line) }
        }
        return lines.joined(separator: "\n") + "\n"
    }

    /// 读 .list 清单
    func fileList(_ pkg: String) -> [String] {
        let p = infoDir + "/" + pkg + ".list"
        guard let t = try? String(contentsOfFile: p, encoding: .utf8) else { return [] }
        return t.components(separatedBy: "\n")
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { $0.hasPrefix("/") && $0 != "/." }
    }

    /// 读维护脚本
    func maintainerScript(_ pkg: String, _ name: String) -> Data? {
        let p = infoDir + "/" + pkg + "." + name
        if let d = FileManager.default.contents(atPath: p) { return d }
        // 退回 pkgmirror 原始副本
        let mirror = root + "/var/mobile/Library/pkgmirror/DEBIAN." + pkg + "/" + name
        return FileManager.default.contents(atPath: mirror)
    }

    /// 路径解析：先 jbroot，再真系统根
    func resolve(_ debPath: String) -> String? {
        let fm = FileManager.default
        if !root.isEmpty {
            let p = root + debPath
            if fm.fileExists(atPath: p) { return p }
        }
        if fm.fileExists(atPath: debPath) { return debPath }
        return nil
    }
}

// MARK: - tar / ar 写入

/// 极简 ustar 写入器
struct TarWriter {
    private(set) var data = Data()
    var now: Date = Date()

    private mutating func oct(_ v: UInt64, _ width: Int) -> [UInt8] {
        var out = [UInt8](repeating: UInt8(ascii: "0"), count: width)
        out[width - 1] = 0
        var val = v
        var i = width - 2
        while val > 0 && i >= 0 {
            out[i] = UInt8(ascii: "0") + UInt8(val & 7)
            val >>= 3
            i -= 1
        }
        return out
    }

    /// 把 arcname 切成 name(100) / prefix(155)
    private func splitName(_ arc: String) -> (String, String) {
        if arc.utf8.count <= 100 { return (arc, "") }
        let chars = Array(arc)
        for cut in stride(from: chars.count - 1, through: 1, by: -1) where chars[cut] == "/" {
            let prefix = String(chars[0..<cut])
            let name = String(chars[(cut + 1)...])
            if prefix.utf8.count <= 155 && name.utf8.count <= 100 { return (name, prefix) }
        }
        return (String(chars.prefix(100)), "")
    }

    private mutating func header(name: String, mode: UInt32, size: UInt64,
                                 typeflag: UInt8, linkname: String, mtime: Date) {
        var h = [UInt8](repeating: 0, count: 512)
        let (nm, prefix) = splitName(name)
        func put(_ s: String, at off: Int, max: Int) {
            let b = Array(s.utf8.prefix(max))
            for (i, v) in b.enumerated() { h[off + i] = v }
        }
        put(nm, at: 0, max: 100)
        let md = oct(UInt64(mode & 0o7777), 8);  for (i, v) in md.enumerated() { h[100 + i] = v }
        let uid = oct(0, 8);                      for (i, v) in uid.enumerated() { h[108 + i] = v }
        let gid = oct(0, 8);                      for (i, v) in gid.enumerated() { h[116 + i] = v }
        let sz = oct(size, 12);                   for (i, v) in sz.enumerated() { h[124 + i] = v }
        let mt = oct(UInt64(mtime.timeIntervalSince1970), 12)
        for (i, v) in mt.enumerated() { h[136 + i] = v }
        h[156] = typeflag
        put(linkname, at: 157, max: 100)
        put("ustar", at: 257, max: 6)      // "ustar\0"
        h[263] = UInt8(ascii: "0"); h[264] = UInt8(ascii: "0")
        put("root", at: 265, max: 32)
        put("root", at: 297, max: 32)
        put(prefix, at: 345, max: 155)

        // 校验和：先全空格
        for i in 148..<156 { h[i] = UInt8(ascii: " ") }
        var sum: UInt64 = 0
        for b in h { sum += UInt64(b) }
        let cs = oct(sum, 7)
        for (i, v) in cs.enumerated() { h[148 + i] = v }
        h[155] = UInt8(ascii: " ")
        data.append(contentsOf: h)
    }

    private mutating func pad(_ size: UInt64) {
        let rem = Int(size % 512)
        if rem != 0 { data.append(contentsOf: [UInt8](repeating: 0, count: 512 - rem)) }
    }

    mutating func addDirectory(_ arc: String, mode: UInt32 = 0o755, mtime: Date) {
        let dirName = arc.hasSuffix("/") ? arc : arc + "/"
        header(name: dirName, mode: mode, size: 0, typeflag: UInt8(ascii: "5"),
               linkname: "", mtime: mtime)
    }

    mutating func addSymlink(_ arc: String, target: String, mtime: Date) {
        header(name: arc, mode: 0o777, size: 0, typeflag: UInt8(ascii: "2"),
               linkname: target, mtime: mtime)
    }

    mutating func addFile(_ arc: String, body: Data, mode: UInt32, mtime: Date) {
        header(name: arc, mode: mode, size: UInt64(body.count), typeflag: UInt8(ascii: "0"),
               linkname: "", mtime: mtime)
        data.append(body)
        pad(UInt64(body.count))
    }

    mutating func finish() {
        data.append(contentsOf: [UInt8](repeating: 0, count: 1024))
    }
}

/// 极简 ar 写入器（Debian 标准）
struct ArWriter {
    private(set) var data = Data()

    init() {
        data.append(contentsOf: Array("!<arch>\n".utf8))
    }

    private static func space(_ v: String, _ width: Int) -> String {
        let b = Array(v.utf8.prefix(width))
        return String(decoding: b, as: UTF8.self)
            + String(repeating: " ", count: max(0, width - b.count))
    }

    private static func octStr(_ v: UInt64, _ width: Int) -> String {
        var s = String(v, radix: 8)
        if s.count > width { s = String(s.prefix(width)) }
        return String(repeating: " ", count: 0) + s + String(repeating: " ", count: width - s.count)
    }

    mutating func add(name: String, body: Data) {
        let size = body.count
        var h = ""
        h += Self.space(name, 16)
        h += Self.octStr(UInt64(Date().timeIntervalSince1970), 12)
        h += Self.space("0", 6)
        h += Self.space("0", 6)
        h += Self.space("100644", 8)
        h += Self.space(String(size), 10)
        h += "`\n"
        data.append(contentsOf: Array(h.utf8))
        data.append(body)
        if size % 2 == 1 { data.append(UInt8(ascii: "\n")) }
    }
}

// MARK: - 导出器

final class DebBuilder {

    let db: DpkgDatabase

    init(db: DpkgDatabase) {
        self.db = db
    }

    /// 导出单个包到 outPath
    @discardableResult
    func export(package pkg: String, to outPath: String,
                progress: ((String) -> Void)? = nil) throws -> Int {
        let fm = FileManager.default

        guard let blk = db.statusBlock(pkg) else { throw DebError.packageNotFound(pkg) }
        if let st = DpkgDatabase.field("Status", in: blk), !st.contains("install ok installed") {
            throw DebError.notInstalled(pkg)
        }

        // ---- 1. 解析清单，抓文件 ----
        let listed = db.fileList(pkg)
        guard !listed.isEmpty else { throw DebError.noFiles(pkg) }

        struct Entry { let rel: String; let real: String; let isDir: Bool; let isLink: Bool }
        var entries: [Entry] = []
        var missing = 0

        for debPath in listed {
            guard let real = db.resolve(debPath) else { missing += 1; continue }
            var isDir: ObjCBool = false
            let exists = fm.fileExists(atPath: real, isDirectory: &isDir)
            let attrs = try? fm.attributesOfItem(atPath: real)
            let isLink = (attrs?[.type] as? FileAttributeType) == .typeSymbolicLink
            entries.append(Entry(rel: String(debPath.dropFirst()), real: real,
                                 isDir: exists && isDir.boolValue, isLink: isLink))
        }
        guard !entries.isEmpty else { throw DebError.noFiles(pkg) }
        progress?("抓到 \(entries.count) 个路径，\(missing) 个已丢失")

        // ---- 2. 生成 md5sums ----
        var md5Lines: [String] = []
        for e in entries where !e.isDir && !e.isLink {
            if let h = MD5File.hash(path: e.real) {
                md5Lines.append("\(h)  \(e.rel)")
            }
        }
        md5Lines.sort { $0.split(separator: " ").last! < $1.split(separator: " ").last! }
        let md5Text = md5Lines.joined(separator: "\n") + "\n"

        // ---- 3. control ----
        guard var control = db.controlText(pkg) else { throw DebError.invalidPackage(pkg) }
        if !control.hasSuffix("\n") { control += "\n" }

        // ---- 4. data.tar.gz ----
        var tar = TarWriter()
        let mtime = Date()
        // 目录优先（去重）
        var seenDirs = Set<String>()
        for e in entries where e.isDir {
            if seenDirs.insert(e.rel).inserted { tar.addDirectory(e.rel, mtime: mtime) }
        }
        // 文件与链接
        for e in entries where !e.isDir {
            if e.isLink {
                if let t = try? fm.destinationOfSymbolicLink(atPath: e.real) {
                    tar.addSymlink(e.rel, target: t, mtime: mtime)
                }
            } else {
                guard let body = fm.contents(atPath: e.real) else { continue }
                let attrs = try? fm.attributesOfItem(atPath: e.real)
                let posix = (attrs?[.posixPermissions] as? NSNumber)?.uint32Value ?? 0o644
                tar.addFile(e.rel, body: body, mode: posix, mtime: mtime)
            }
        }
        tar.finish()
        guard let dataGz = Gzip.compress(tar.data) else { throw DebError.writeFailed("gzip data") }

        // ---- 5. control.tar.gz ----
        var ctar = TarWriter()
        ctar.addDirectory(".", mtime: mtime)
        ctar.addFile("./control", body: Data(control.utf8), mode: 0o644, mtime: mtime)
        ctar.addFile("./md5sums", body: Data(md5Text.utf8), mode: 0o644, mtime: mtime)
        for name in ["preinst", "postinst", "prerm", "postrm"] {
            if let body = db.maintainerScript(pkg, name) {
                ctar.addFile("./" + name, body: body, mode: 0o755, mtime: mtime)
            }
        }
        if let conf = db.maintainerScript(pkg, "conffiles") {
            ctar.addFile("./conffiles", body: conf, mode: 0o644, mtime: mtime)
        }
        ctar.finish()
        guard let ctrlGz = Gzip.compress(ctar.data) else { throw DebError.writeFailed("gzip control") }

        // ---- 6. ar 封包 ----
        var ar = ArWriter()
        ar.add(name: "debian-binary", body: Data("2.0\n".utf8))
        ar.add(name: "control.tar.gz", body: ctrlGz)
        ar.add(name: "data.tar.gz", body: dataGz)

        // ---- 7. 写盘 ----
        let dir = (outPath as NSString).deletingLastPathComponent
        if !dir.isEmpty {
            try? fm.createDirectory(atPath: dir, withIntermediateDirectories: true)
        }
        do {
            try ar.data.write(to: URL(fileURLWithPath: outPath))
        } catch {
            throw DebError.writeFailed(error.localizedDescription)
        }
        progress?("完成：\(pkg) → \(outPath)（\(ar.data.count) 字节，\(entries.count) 项）")
        return ar.data.count
    }

    /// 默认输出目录
    static func defaultOutputDir() -> String {
        let docs = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
        let d = docs.appendingPathComponent("JiboDeb").path
        try? FileManager.default.createDirectory(atPath: d, withIntermediateDirectories: true)
        return d
    }
}