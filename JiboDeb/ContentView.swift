//
//  ContentView.swift
//  JiboDeb
//

import SwiftUI

struct ContentView: View {
    @EnvironmentObject var store: PackageStore
    @State private var selected: InstalledPackage?
    @State private var showLog = false

    var body: some View {
        NavigationView {
            List {
                Section {
                    HStack {
                        Image(systemName: "cylinder.split.1x2")
                            .foregroundColor(.accentColor)
                        VStack(alignment: .leading, spacing: 2) {
                            Text("dpkg 数据库")
                                .font(.caption)
                                .foregroundColor(.secondary)
                            Text(store.dbRoot)
                                .font(.system(.footnote, design: .monospaced))
                        }
                    }
                    HStack {
                        Image(systemName: "shippingbox")
                            .foregroundColor(.accentColor)
                        Text(store.statusLine)
                            .font(.footnote)
                            .foregroundColor(.secondary)
                    }
                }

                Section {
                    ForEach(store.filtered) { pkg in
                        Button {
                            selected = pkg
                        } label: {
                            PackageRow(pkg: pkg)
                        }
                        .buttonStyle(.plain)
                        .swipeActions(edge: .trailing, allowsFullSwipe: true) {
                            Button {
                                store.export(pkg)
                            } label: {
                                Label("导出", systemImage: "square.and.arrow.up")
                            }
                            .tint(.blue)
                        }
                    }
                }
            }
            .listStyle(.insetGrouped)
            .navigationTitle("季伯导出")
            .searchable(text: $store.searchText, prompt: "搜包名 / 名称 / 描述")
            .refreshable { store.reload() }
            .toolbar {
                ToolbarItem(placement: .navigationBarLeading) {
                    Button {
                        showLog = true
                    } label: {
                        Image(systemName: "text.alignleft")
                    }
                }
                ToolbarItem(placement: .navigationBarTrailing) {
                    Button {
                        store.exportAll()
                    } label: {
                        Image(systemName: "square.and.arrow.down.on.square")
                    }
                    .disabled(store.isWorking || store.packages.isEmpty)
                }
            }
            .overlay {
                if store.isWorking {
                    ProgressView(store.statusLine)
                        .padding()
                        .background(
                            RoundedRectangle(cornerRadius: 12)
                                .fill(Color(UIColor.secondarySystemBackground))
                        )
                }
            }
            .sheet(item: $selected) { pkg in
                DetailView(pkg: pkg)
                    .environmentObject(store)
            }
            .sheet(isPresented: $showLog) {
                LogView()
                    .environmentObject(store)
            }
        }
        .navigationViewStyle(.stack)
    }
}

// MARK: - 行

struct PackageRow: View {
    let pkg: InstalledPackage

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            HStack {
                Text(pkg.displayName)
                    .font(.system(.body, design: .rounded).weight(.medium))
                    .lineLimit(1)
                Spacer()
                Text(pkg.version)
                    .font(.caption2)
                    .foregroundColor(.secondary)
            }
            Text(pkg.id)
                .font(.system(.caption2, design: .monospaced))
                .foregroundColor(.secondary)
                .lineLimit(1)
            if !pkg.desc.isEmpty {
                Text(pkg.desc)
                    .font(.caption2)
                    .foregroundColor(.secondary.opacity(0.8))
                    .lineLimit(2)
            }
        }
        .padding(.vertical, 2)
        .contentShape(Rectangle())
    }
}

// MARK: - iOS 15 兼容的 key/value 行（LabeledContent 是 iOS 16+）

struct KeyValueRow: View {
    let key: String
    let value: String
    var mono: Bool = false

    var body: some View {
        HStack {
            Text(key)
            Spacer()
            if mono {
                Text(value)
                    .font(.system(.footnote, design: .monospaced))
                    .foregroundColor(.secondary)
                    .lineLimit(1)
                    .truncationMode(.middle)
            } else {
                Text(value)
                    .foregroundColor(.secondary)
            }
        }
    }
}

// MARK: - 详情

struct DetailView: View {
    let pkg: InstalledPackage
    @EnvironmentObject var store: PackageStore
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationView {
            Form {
                Section(header: Text("标识")) {
                    KeyValueRow(key: "包名", value: pkg.id, mono: true)
                    KeyValueRow(key: "版本", value: pkg.version)
                    KeyValueRow(key: "架构", value: pkg.arch, mono: true)
                    if !pkg.installedSize.isEmpty {
                        KeyValueRow(key: "安装大小", value: pkg.installedSize + " KB")
                    }
                }
                if !pkg.desc.isEmpty {
                    Section(header: Text("描述")) {
                        Text(pkg.desc)
                            .font(.footnote)
                    }
                }
                Section {
                    Button {
                        store.export(pkg)
                        dismiss()
                    } label: {
                        Label("导出为 deb", systemImage: "square.and.arrow.up")
                    }
                }
                Section(header: Text("说明")) {
                    Text("导出结果在「文件」App → 季伯导出 → JiboDeb 目录下。")
                        .font(.caption)
                        .foregroundColor(.secondary)
                }
            }
            .navigationTitle(pkg.displayName)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("关闭") { dismiss() }
                }
            }
        }
    }
}

// MARK: - 日志

struct LogView: View {
    @EnvironmentObject var store: PackageStore
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationView {
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 4) {
                    ForEach(Array(store.log.enumerated()), id: \.offset) { _, line in
                        Text(line)
                            .font(.system(.caption2, design: .monospaced))
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
                .padding()
            }
            .navigationTitle("日志")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("关闭") { dismiss() }
                }
            }
        }
    }
}