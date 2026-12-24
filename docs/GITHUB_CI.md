# GitHub 仓库与 iOS CI

## 仓库

- URL：<https://github.com/zerochans/Bioforge-Demo>
- 默认分支：`main`
- 仓库根目录对应本地 `v3.0.0`，即包含 `web/`、`backend/`、`ios/`、`docs/` 的目录。
- 不提交 `runtime/`、`logs/`、`run1/`、`android/build/`、`android/keystore/`、`ios/build/`、数据库、token、session secret 和任何 Apple 私钥。

## 已纳入仓库的内容

| 内容 | 路径 |
|---|---|
| Web/PWA | `web/` |
| FastAPI 后端 | `backend/` |
| 数据与案例 | `data/` |
| Python 脚本 | `scripts/` |
| 测试 | `tests/` |
| Android 源码 | `android/app/`、`android/build_apk.sh` |
| Android 最终 APK | `dist/BioForgeStudio-3.2.2.apk`（强制加入） |
| iOS Xcode 工程 | `ios/BioForgeStudio.xcodeproj` |
| iOS 源码/资源 | `ios/BioForgeStudio/`、`ios/www/` |
| iOS CI 脚本 | `ios/ci/build_unsigned_ipa.sh` |
| GitHub Actions | `.github/workflows/build-ios-unsigned.yml` |
| 文档 | `README.md`、`docs/`、`CHANGELOG.md`、`RELEASES.md` |
| 容器部署 | `Dockerfile`、`docker-compose.yml`、`deploy/` |

## 未签名 IPA 构建

workflow 在 GitHub 的 macOS runner 上执行：

```bash
xcodebuild \
  -project ios/BioForgeStudio.xcodeproj \
  -scheme BioForgeStudio \
  -configuration Release \
  -destination 'generic/platform=iOS' \
  -derivedDataPath ios/build/DerivedData \
  CODE_SIGNING_ALLOWED=NO \
  CODE_SIGNING_REQUIRED=NO \
  build
```

随后把 `BioForgeStudio.app` 放入 `Payload/` 并打包为：

```text
dist/BioForgeStudio-3.2.2-unsigned.ipa
dist/BioForgeStudio-3.2.2-unsigned.ipa.sha256
```

触发方式：

1. 打开 <https://github.com/zerochans/Bioforge-Demo/actions/workflows/build-ios-unsigned.yml>。
2. 点击 **Run workflow**。
3. 等待 macOS job 完成。
4. 直接下载 Release IPA：[BioForgeStudio-3.2.2-unsigned.ipa](https://github.com/zerochans/Bioforge-Demo/releases/download/ios-unsigned-3.2.2/BioForgeStudio-3.2.2-unsigned.ipa)；或下载 artifact `BioForgeStudio-3.2.2-unsigned-ipa`。

push 到 `main` 且改动涉及 `ios/BioForgeStudio/**`、`ios/BioForgeStudio.xcodeproj/**`、`ios/www/**`、`ios/ci/**`、`ios/project.yml`、`web/**`、`scripts/sync_ios_web.sh` 或 workflow 本身时，也会自动触发；只改 `ios/README.md` 或文档不会触发。

## 安装到 iPhone

未签名 IPA 不能直接安装。可选：

- **免费自签**：Windows/macOS 上使用 Sideloadly 或 AltStore，登录自己的 Apple ID，把未签名 IPA 重签后安装。免费 provisioning 通常 7 天到期，需要重新签名；设备数量和个人使用范围受 Apple 限制。
- **正式签名**：使用 Apple Developer Program 的 Development/Ad Hoc/App Store 证书和 provisioning profile，通过 Xcode Archive 或签名版 CI 导出 `.ipa`。TestFlight/App Store 还需要 Apple 审核。
- **临时网页入口**：在 iPhone Safari 打开服务器地址并“添加到主屏幕”，可得到 PWA 入口，但这不是原生 IPA，也不能替代 App Store 安装。

安装后在 App 首次启动页面填写服务器地址。手机必须能访问该地址；例如当前局域网服务器可用 `http://<server-lan-ip>:8010/`，网络变化后以实际 IP 为准。公网必须使用 HTTPS，不要把 `8010` 明文端口直接暴露到公网。

## 签名版 CI 的扩展条件

如果要把签名步骤也放进 GitHub Actions，需要配置：

- Apple Developer Team ID
- 导出的 `.p12` 证书及密码
- 对应 Bundle ID 的 provisioning profile
- `ExportOptions.plist` 的导出方式（development / ad-hoc / app-store）

这些内容必须放在 GitHub Actions Secrets，不要提交到仓库，也不要在 issue、README 或聊天中发送私钥。当前仓库只包含未签名构建，没有 Apple 证书、私钥或 provisioning profile。

## 验证记录

- workflow YAML：`actionlint 1.7.12` 通过。
- 构建脚本：`bash -n` 通过。
- Linux 主机无法运行 `xcodebuild`；实际 macOS 编译必须在 GitHub Actions 或 macOS 本机执行。
- 当前仓库中的 APK：370,287 bytes，SHA-256 `1bb9c7f9b30c073629591d1c6b80e9cff907b42f2d80e8835d88ba67006dd34c`，versionCode 10 / versionName 3.4.0，v2/v3 签名通过。
- CI run #1：[41571174925](https://github.com/zerochans/Bioforge-Demo/actions/runs/41571174925)，head `d237f3a`，结论 `success`；artifact 631,892 bytes。
- CI run #2：[41571598315](https://github.com/zerochans/Bioforge-Demo/actions/runs/41571598315)，head `4caa64f`，结论 `success`；artifact 631,893 bytes。
- CI run #3：[41572031544](https://github.com/zerochans/Bioforge-Demo/actions/runs/41572031544)，head `c751894`，2026-11-03T03:24:39Z 至 03:27:25Z，结论 `success`；artifact `13201921951`，631,894 bytes；新增 Release 发布步骤成功。
- CI run #5（最新，3.4.0）：[42540595727](https://github.com/zerochans/Bioforge-Demo/actions/runs/42540595727)，head `47b86ea`，2026-11-09T00:30:52Z 至 00:31:53Z，结论 `success`；artifact `13641271914`，647,164 bytes；Release `ios-unsigned-3.4.0` 发布成功。
- 公开 Release：[ios-unsigned-3.2.2](https://github.com/zerochans/Bioforge-Demo/releases/tag/ios-unsigned-3.2.2)。IPA 634,728 bytes，SHA-256 `d7186d551cff597d8f913883103674eb1ce2c71e302e80b19cb0091792e5964d`，无需登录即可下载；已校验为 arm64、Bundle ID `ai.bioforge.studio`、3.2.2 (8)、shell-13，无 provisioning/code signature。
- iOS 当前状态：3.4.0 未签名 IPA 已发布（650,060 bytes，SHA-256 `ccd2cb867d00898639c5ab95b3595646c1426906321238fa2f8ee44bdbc2357c`）；尚未产出签名 `.ipa`，未做真机验收。

## 3.3.0 构建变更

- `APP_VERSION` 升至 `3.3.0`；artifact、IPA、Release tag 和标题改用该变量，避免多处硬编码。
- 3.3.0 的 Web 资源已同步到 `ios/www/`，Service Worker 为 `bioforge-v330-rag-1`。
- 推送 `e834233` 后触发 CI run [41762199614](https://github.com/zerochans/Bioforge-Demo/actions/runs/41762199614)：job `126352224829` 的 8 个核心步骤全部成功，artifact `13291061904` 637,006 bytes（14 天过期）。
- 触发路径仍包含 `web/**`、`ios/www/**`、`ios/BioForgeStudio/**`、`ios/BioForgeStudio.xcodeproj/**`、`ios/ci/**`、`ios/project.yml` 和 workflow 本身；纯 docs 修改不会触发。
- 未签名 IPA 仍需 Sideloadly/AltStore 或 Apple 证书重签；CI 不包含任何 Apple 私钥或证书。

- 3.3.0 Release：[ios-unsigned-3.3.0](https://github.com/zerochans/Bioforge-Demo/releases/tag/ios-unsigned-3.3.0)；IPA 639,818 bytes，SHA-256 `61b17723935dbd30a99b9c26e77fc74759ae051c9529ebbd1edfb644ac198b10`；已下载校验 Bundle ID `ai.bioforge.studio`、版本 3.3.0 (9)、iOS 15.0+、SW `bioforge-v330-rag-1`，无 provisioning/code signature（确为未签名）。


## 3.4.0 CI 状态

- `.github/workflows/build-ios-unsigned.yml` 与 `ios/ci/build_unsigned_ipa.sh` 的 `APP_VERSION` 已改为 `3.4.0`；Xcode 工程 `MARKETING_VERSION=3.4.0`、`CURRENT_PROJECT_VERSION=10`。
- 推送 `47b86ea` 触发 run [42540595727](https://github.com/zerochans/Bioforge-Demo/actions/runs/42540595727)（run_number 5，2026-11-09T00:30:52Z–00:31:53Z），8 个核心步骤全部成功；artifact `13641271914`（647,164 bytes，14 天过期）。
- Release [ios-unsigned-3.4.0](https://github.com/zerochans/Bioforge-Demo/releases/tag/ios-unsigned-3.4.0) 已发布：IPA 650,060 bytes，SHA-256 `ccd2cb867d00898639c5ab95b3595646c1426906321238fa2f8ee44bdbc2357c`；已下载校验 arm64、Bundle ID `ai.bioforge.studio`、3.4.0 (10)、iOS 15.0+、SW `bioforge-v340-1`，无 provisioning/code signature。
- 推送包含 `ios/**`、`web/**`、`scripts/sync_ios_web.sh` 或该 workflow 的提交后，才会触发 macOS 构建。iOS 真机安装仍需 Sideloadly/AltStore 或 Apple Developer 证书重签。
