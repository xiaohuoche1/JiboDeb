# 季伯导出 JiboDeb

把已安装的插件反向打成 `.deb` —— 源下架、私有源、改过的包都能导出。

## 为什么重做

前六版都闪退。原因不是打包逻辑，而是**手工拼 Mach-O 这条路本身不可靠**：

- `ld64.lld` 对 iOS 目标写出的 `LC_DYLD_EXPORTS_TRIE` 与 `LC_DYLD_CHAINED_FIXUPS` 会指向同一处，dyld 两边都解析失败
- 手工改 header 后所有 section / symtab 偏移会错位
- 没有真 SDK 时 UIKit 链接不可靠
- `Info.plist` 少一个 `UIApplicationSceneManifest` 就起不来

这一版改用**已验证可行的方案**：SwiftUI + GitHub CI 上的真实 iOS SDK（macOS runner）编译，
和 JiboCleaner 完全同一套架构。

## 结构

```
JiboDeb/
├── JiboDeb/                     Swift 源码
│   ├── JiboDebApp.swift         @main + PackageStore（数据层）
│   ├── ContentView.swift        列表 / 搜索 / 详情 / 日志
│   ├── DebBuilder.swift         dpkg 解析 + tar 头 + ar 头（核心）
│   ├── MD5.swift                纯 Swift MD5
│   ├── Gzip.swift               zlib 封装
│   ├── Info.plist               含 UIApplicationSceneManifest
│   └── JiboDeb.entitlements     platform-application + no-sandbox
├── assets/icons/                10 张图标 + 1024
├── layout/DEBIAN/               postinst（含 uicache）/ prerm
├── control
└── .github/workflows/build.yml  CI：swiftc 编译 + ldid 签名 + 打 deb
```

## 核心：不用 dpkg-deb

iOS 上 `dpkg-deb` 不一定在 PATH（rootless 尤其），这里全部自己实现：

| 组件 | 实现 |
|---|---|
| tar 头 | `TarWriter`，手写 512 字节 ustar（含 prefix 切分、符号链接） |
| ar 头 | `ArWriter`，Debian 标准，注意结尾魔数是「反引号 + 换行」 |
| gzip | 系统 `libz`（iOS 自带） |
| md5 | 纯 Swift 实现（避开 CommonCrypto deprecation） |

## CI 做的事

1. `swiftc -target arm64-apple-ios15.0 -parse-as-library` 编译 SwiftUI App
2. 断言二进制结构（`MH_MAGIC_64` / arm64 / `LC_MAIN` / `EXPORTS_TRIE` 与 `FIXUPS` 不重叠）
3. `ldid -S` 注入 entitlements，并断言 `platform-application` 真的嵌进去了
4. `dpkg-deb --root-owner-group -Z xz` 打 deb
5. 门禁：架构、`var/jb` 前缀、主程序是 Mach-O、plist 含 Scene
6. 推送 `build-<scheme>-<run_id>` 分支存放产物

## 产物

| 环境 | 架构 | 前缀 |
|---|---|---|
| rootless | `iphoneos-arm64` | `var/jb` |
| roothide | `iphoneos-arm64e` | 无 |

## 用法

装好后桌面出现「季伯导出」：

- 列表展示所有已安装插件（名字 + 包名 + 版本 + 描述）
- 搜索包名 / 名称 / 描述
- **左滑** 单项导出，或右上角按钮全部导出
- 结果在「文件」App → 季伯导出 → `JiboDeb` 目录
- 也支持 `jibodeb://export?pkg=com.xxx` 直接唤起并导出

## 目标平台

iOS 15.0 – 17.3.1，iPhone + iPad，arm64 / arm64e。