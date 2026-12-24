//
//  JiboDebApp.swift
//  JiboDeb
//
//  App 入口。用 SwiftUI 的 App 协议，iOS 15+ 直接用，
// 不手写 UIApplicationMain、不碰 ObjC runtime。
//

import SwiftUI
import Combine
import Foundation

@main
struct JiboDebApp: App {
    @StateObject private var store = PackageStore()

    var body: some Scene {
        WindowGroup {
            ContentView()
                .environmentObject(store)
                .onOpenURL { url in
                    store.handleURL(url)
                }
        }
    }
}

// MARK: - 数据层

@MainActor
final class PackageStore: ObservableObject {

    @Published var packages: [InstalledPackage] = []
    @Published var searchText: String = ""
    @Published var isWorking = false
    @Published var statusLine: String = ""
    @Published var dbRoot: String = "（探测中）"
    @Published var log: [String] = []
    @Published var exportedPaths: [String] = []

    private var db: DpkgDatabase?
    private var builder: DebBuilder?

    var filtered: [InstalledPackage] {
        if searchText.isEmpty { return packages }
        let q = searchText.lowercased()
        return packages.filter {
            $0.id.lowercased().contains(q)
            || $0.name.lowercased().contains(q)
            || $0.desc.lowercased().contains(q)
        }
    }

    init() {
        reload()
    }

    func reload() {
        guard let detected = DpkgDatabase.detect() else {
            dbRoot = "（找不到 dpkg 数据库）"
            statusLine = "请检查越狱环境"
            return
        }
        db = detected
        builder = DebBuilder(db: detected)
        dbRoot = detected.root.isEmpty ? "/" : detected.root
        packages = detected.installedPackages()
        statusLine = "共 \(packages.count) 个已安装包"
        append("数据库：\(dbRoot)，\(packages.count) 个包")
    }

    func append(_ s: String) {
        let f = DateFormatter()
        f.dateFormat = "HH:mm:ss"
        log.insert("[\(f.string(from: Date()))] \(s)", at: 0)
        if log.count > 200 { log.removeLast(log.count - 200) }
    }

    // MARK: 导出

    func export(_ pkg: InstalledPackage) {
        guard !isWorking, let builder else { return }
        isWorking = true
        statusLine = "正在导出 \(pkg.displayName)…"
        let out = DebBuilder.defaultOutputDir() + "/" + pkg.id + ".deb"

        Task.detached(priority: .userInitiated) { [weak self] in
            guard let self else { return }
            do {
                let size = try builder.export(package: pkg.id, to: out) { msg in
                    Task { @MainActor in self.append(msg) }
                }
                await MainActor.run {
                    self.isWorking = false
                    self.statusLine = "完成：\(pkg.displayName)"
                    self.exportedPaths.insert(out, at: 0)
                    self.append("✓ \(pkg.id).deb  \(size) 字节")
                }
            } catch {
                await MainActor.run {
                    self.isWorking = false
                    self.statusLine = "失败：\(error.localizedDescription)"
                    self.append("✗ \(pkg.id)：\(error.localizedDescription)")
                }
            }
        }
    }

    func exportAll() {
        guard !isWorking, let builder = builder else { return }
        isWorking = true
        let list = packages
        statusLine = "正在导出全部 \(list.count) 个…"

        Task.detached(priority: .utility) { [weak self] in
            guard let self else { return }
            var ok = 0, fail = 0
            let dir = DebBuilder.defaultOutputDir()
            for (i, p) in list.enumerated() {
                do {
                    _ = try builder.export(package: p.id,
                                           to: dir + "/" + p.id + ".deb")
                    ok += 1
                } catch {
                    fail += 1
                }
                let msg = "[\(i + 1)/\(list.count)] \(p.id) 累计 成功\(ok) 失败\(fail)"
                await MainActor.run { self.append(msg) }
            }
            await MainActor.run {
                self.isWorking = false
                self.statusLine = "全部完成：成功 \(ok)，失败 \(fail)"
                self.exportedPaths = [dir]
            }
        }
    }

    // MARK: URL

    func handleURL(_ url: URL) {
        guard url.scheme == "jibodeb" else { return }
        guard let comps = URLComponents(url: url, resolvingAgainstBaseURL: false),
              let pkg = comps.queryItems?.first(where: { $0.name == "pkg" })?.value
        else { return }
        if let match = packages.first(where: { $0.id == pkg }) {
            export(match)
        } else {
            append("URL 请求的包不存在：\(pkg)")
        }
    }
}