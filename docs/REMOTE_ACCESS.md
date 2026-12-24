# 远程访问方案：Tailscale Serve / Funnel、Cloudflare Tunnel + Access

> 目标：服务器和手机不在同一 Wi-Fi 时，仍能安全访问 BioForge Studio。
> 不要直接把 `8010` 端口做公网端口转发；公网入口必须使用 HTTPS 和应用登录，并先修改演示密码。

## 当前默认原则

- BioForge 仅监听本机或内网 `8010`，由 Tailscale / 反向代理提供 HTTPS。
- 认证默认开启（`BIOFORGE_REQUIRE_AUTH=1`），普通用户与管理员权限分离。
- 公共共享账号（`shared=true`）禁止自助改密、密保或安全设置，不展示个人反馈、输入历史和助手历史。
- 工具路径、笔记接口、RAG 审核/回滚/权重、知识候选、模型训练/导出与实验室删除仅管理员可用。
- 非管理员 API 响应会移除服务器本地绝对路径、数据库连接串和内部存储目录。
- 会话 Cookie 为 `HttpOnly`、`SameSite=Lax`，HTTPS 下自动加 `Secure`；响应带 CSP、HSTS、`X-Frame-Options: DENY` 等安全头。
- 登录、RAG、助手、设计、训练、忘记密码、头像等接口按真实客户端 IP 限流。

## 方案 A：Tailscale Serve（私网，推荐个人/小团队）

适合：手机和服务器登录同一个 Tailscale tailnet，不需要公开网址。

1. 服务器和手机安装 Tailscale，并登录同一账号/tailnet。
2. 在服务器仓库根目录执行：

```bash
./scripts/tailscale_serve.sh
```

等价手工命令（视 Tailscale 版本）：

```bash
tailscale serve --bg http://127.0.0.1:8010
tailscale serve status
```

3. 手机保持 Tailscale 连接，浏览器打开输出的 `https://<machine>.<tailnet>.ts.net/`，或在 App 中填写该地址。
4. 使用 BioForge 账号登录；会话保存在 WebView Cookie 中。

优点：服务不暴露到公网、无需端口转发、Tailscale 自动签发 HTTPS 证书。
缺点：每个访问者都必须加入该 tailnet。

## 方案 B：Tailscale Funnel（公开 HTTPS，当前用于对外演示）

Funnel 会把本机服务发布到公网互联网，任何知道 URL 的人都能打开登录页。因此启用前必须完成应用层加固（本仓库 v3.8.0 已包含上述认证、限流、权限和路径脱敏）。

当前部署保留既有 `443` 映射（指向原服务 `127.0.0.1:8000`）不变，只为本服务新增 `8443`：

```bash
tailscale funnel --bg --https=8443 http://127.0.0.1:8010
tailscale funnel status
```

输出会给出 `https://<machine>.<tailnet>.ts.net:8443/` 形式的地址；把这个地址填入浏览器或 App 的“服务器地址”。

- 只开放 `8443`，不要改动或删除已有的 `443` 映射。
- 停止本服务的公网入口：`tailscale funnel --https=8443 off`（执行前先 `tailscale funnel status` 核对端口）。
- **不要**在仍有其他 Funnel 映射时执行 `tailscale funnel reset`：它会清空该节点的全部 Funnel 配置，包括 `443`。
- Funnel 是公开入口，不是私网；如需收回访问，停用 `8443` 映射和/或停用公共账号。

Tailscale 工作与隐私说明：

- 设备间数据通过 WireGuard 端到端加密；tailnet 内的协调服务器只负责设备身份、密钥分发、ACL 和 NAT 穿透协调，不转发业务流量。
- Serve 只允许同一 tailnet 内的设备访问；Funnel 在 tailnet 节点上终止 TLS，再由本机代理到 `127.0.0.1:8010`，访问者不需要安装 Tailscale。
- Tailscale 控制平面的设备名、IP、连接元数据等仍受 Tailscale 隐私政策约束；不要把密码、Token 写入 URL 或日志。
- BioForge 自身不启用遥测，不主动上传数据；RAG 仅在本地证据不足且允许外部检索时调用 Europe PMC/OpenAlex 公共 API。

## 方案 C：Cloudflare Tunnel + Access（公开 HTTPS + 身份策略）

适合：外部合作者、不同组织、需要稳定域名和额外身份策略。

1. 域名接入 Cloudflare，安装 `cloudflared`。
2. 创建命名隧道并绑定 DNS：

```bash
cloudflared tunnel login
cloudflared tunnel create bioforge
cloudflared tunnel route dns bioforge bioforge.example.com
```

3. 配置入口（示例 `~/.cloudflared/config.yml`）：

```yaml
tunnel: <TUNNEL_UUID>
credentials-file: /home/<user>/.cloudflared/<TUNNEL_UUID>.json
ingress:
  - hostname: bioforge.example.com
    service: http://127.0.0.1:8010
  - service: http_status:404
```

4. 运行并设为服务：

```bash
cloudflared tunnel run bioforge
sudo cloudflared service install
```

5. 在 Cloudflare Zero Trust → Access 创建应用：
   - hostname：`bioforge.example.com`
   - policy：只允许指定邮箱/域名/一次性 PIN；
   - 不要只依赖 BioForge 的共享账号密码。

6. App 服务器地址填 `https://bioforge.example.com`。

## 三种方案对比

| 项目 | Tailscale Serve | Tailscale Funnel | Cloudflare Tunnel + Access |
|---|---|---|---|
| 是否公网 | 否，仅 tailnet 内 | 是，公开 HTTPS | 是，受 Access 策略保护 |
| 谁可访问 | 加入 tailnet 的设备 | 任何拿到 URL 的人 | 通过身份策略的用户 |
| HTTPS | Tailscale 自动证书 | Tailscale 自动证书 | Cloudflare 边缘证书 |
| 手机配置 | 装 Tailscale + 输 ts.net 地址 | 直接输 `:8443` HTTPS 地址 | 直接输 HTTPS 域名 |
| 隐私/暴露面 | 最小，私网 | 公网登录页，暴露面最大 | 取决于 Access 配置 |
| 适用 | 个人、小团队、最高隐私 | 临时公开展示 | 合作者、跨组织、稳定入口 |
| 主要风险 | tailnet 成员权限过大 | 公网扫描/暴力登录/共享账号滥用 | Access 策略配置错误或被绕过 |

## 故障排查：`missing or invalid API token`

这不是首页或静态文件损坏，而是**直接请求了需要登录的 API** 而没有有效会话 Cookie（或 Bearer Token），服务器返回 HTTP 401。处理方式：

1. 浏览器打开站点根地址 `/`（公网地址带 `:8443`），不要直接打开 `/api/...` URL。
2. 如果首页显示旧登录状态或认证错误，清除该站点的 Cookie/缓存，或用无痕窗口重新登录。
3. 检查服务器时间、Cookie 的 `Secure` 设置以及是否通过 HTTPS 访问。
4. 外部脚本调用需先 `POST /api/auth/login` 保存 Cookie，或使用管理员私有 Token；普通共享账号不建议使用 Token。

## 验收步骤

```bash
curl -fsS https://<your-host>:8443/api/health
curl -fsS https://<your-host>:8443/api/v3/rag/status
```

然后在手机或浏览器中：

1. 用公共账号登录（凭据文件在服务器 `runtime/public_account.txt`，不要在聊天或截图中公开密码）；
2. 确认“使用指南”中问 BioForge 的审核按钮与审核队列对普通用户隐藏，但提问和反馈可用；
3. 确认“设置”中管理员工具路径保存按钮、用户管理卡片对普通用户隐藏；
4. 确认普通用户访问 `/api/v3/notes`、`/api/v3/rag/reviews`、`/api/v3/rag/weights`、`/api/v3/knowledge/candidates`、`/api/model/feedback` 返回 `403`；
5. 确认响应中不含 `/home/`、`/data/`、数据库连接串或服务器绝对路径。

## 安全清单

- 首次部署后立即修改演示管理员密码，不要提交 `runtime/`、`.env`、数据库、日志、Token、Tailscale auth key 或 Cloudflare Tunnel 凭据。
- PostgreSQL 容器端口仅绑定 `127.0.0.1:5433`（对应 [docker-compose.yml](../docker-compose.yml)），不要把数据库端口开放到局域网/Tailscale；应用日志与 `runtime/` 已加入 `.gitignore`。
- 公共共享账号只用于公开演示，不保存隐私数据；不再需要公网入口时停止 Funnel `8443`。
- App 的“服务器地址”只保存 URL；登录 Cookie 由系统 WebKit 保存。
- 远程访问只解决网络路径；管理员审核、回滚、证据链接仍在服务器端执行。
- 不在公开渠道公布管理员凭据文件或服务器内部目录；备份时包含 `runtime/` 与文献库，但备份文件不得提交 Git。
