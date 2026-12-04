# ldo — linux.do 只读 CLI

基于 Discourse 官方 JSON API 的服务器端只读工具，设计依据是对第三方客户端
[fluxdo](https://github.com/Lingyan000/fluxdo) 的源码研读（见 docs/fluxdo-notes.md）。

## 用法

```bash
python3 ~/workspace/opencli/linux-do/ldo.py latest [--page 0] [--limit 30]
python3 ~/workspace/opencli/linux-do/ldo.py topic <话题ID> [--posts 20]
python3 ~/workspace/opencli/linux-do/ldo.py search <关键词> [--limit 20]
python3 ~/workspace/opencli/linux-do/ldo.py categories
python3 ~/workspace/opencli/linux-do/ldo.py whoami          # 验证 cookie 对应用户
```

- 默认输出裁剪后的 JSON（便于脚本消费）；`--human` 人类可读；`--raw` 原样输出 API JSON。
- 全局开关 `--base`、`--cookie-file`、`--timeout` 放在子命令前；`--human`/`--raw`/`--user-agent`/`--impersonate` 前后均可。
- 退出码：0 成功；3 被 Cloudflare 挑战；4 限流；5 需要登录/cookie 失效；1 其他错误。

## 鉴权（可选）

匿名只能读公开内容，且容易被 Cloudflare 拦（见下）。读登录可见内容时带 cookie：

- `--cookie-file <路径>`，或环境变量 `LINUXDO_COOKIE_FILE`（文件路径）、`LINUXDO_COOKIE`（整段 Cookie 头）。
- 默认自动尝试 `~/.config/linux-do/cookie.txt`。
- 文件格式三种均可：整段 Cookie 头字符串、逐行 `key=value`、浏览器导出的 Netscape cookies.txt。
- 文件权限设 600。凭据不写进代码、不出现在输出里。
- cookie 需要的关键项：`_t`（登录令牌）、`_forum_session`、`cf_clearance`。
  注意 `cf_clearance` 与出口 IP 和 UA 绑定，从本地浏览器导出后拿到另一台服务器上可能直接失效。

## 在自己 Mac 上跑：直接读浏览器 cookie（--from-browser）

懒得手动导出 cookie 时，在 Mac 本机用 `--from-browser` 让 CLI 直接从浏览器里提取：

```bash
python3 ldo.py --from-browser ego latest            # Ego Lite（多开主力，优先用这个）
python3 ldo.py --from-browser chrome whoami         # 先验证读到的登录态是谁
python3 ldo.py --from-browser auto search 羊毛       # 按 ego→chrome→edge→brave→chromium→arc→firefox 自动找
python3 ldo.py --from-browser firefox --save-cookie latest
                                                    # 提取后顺手存回 ~/.config/linux-do/cookie.txt（600）
                                                    # 之后不带 --from-browser 也能直接复用
```

- 支持：`ego` / `chrome` / `edge` / `brave` / `chromium` / `arc` / `firefox` / `auto`。
  **Safari 不支持**（二进制 cookie 格式 + 需要给终端开完全磁盘访问权限），用它登录的话请改走上面的导出文件方式。
- **只读你指定的那一个浏览器，绝不跨浏览器合并 cookie。** 同一浏览器内会扫描全部
  profile（Chrome 系的 `Default`、`Profile *`；Firefox 的各 profile；Ego 的各
  `<profileId>` 目录），选真正含 `_t` 的那个，而不是盲目读 Default；多个 profile
  都有 `_t` 时逐个做 whoami 探测，优先用能通过的。实际用了哪个浏览器 + 哪个
  profile 会打在 stderr 上（cookie 值从不打印）。
- Chromium 系的 cookie 是加密的，解密要读 macOS 钥匙串里的 Safe Storage 密码：
  **首次读取时系统会弹窗问是否允许终端访问钥匙串，点「允许」即可**（选「总是允许」
  以后就不再问）。这一步只能在 Mac 上做；在 Linux/服务器上会直接报明确错误。
- Ego Lite 的数据目录是 `~/Library/Application Support/Citro Labs/ego lite/`
  （在厂商目录 Citro Labs 下，不在按 ego 名字找得到的地方），每个 `<profileId>/`
  子目录是一个 profile，`Cookies` 文件就在 profile 根下（也探测 `Network/Cookies`）；
  钥匙串服务名是小写的 `ego safe storage`（account `ego`）。这些已写死为主路径，
  另有大小写变体兜底；万一都对不上，报错会列出试过的全部路径和服务名，
  对照你机器上的实际目录回报即可补进配置表。
- 提取成功后，stderr 会打印**本次实际发送的 cookie 名字列表**（只有名字，绝不
  打印值），例如「发送 cookie：_forum_session、_t、cf_clearance」，一眼就能确认
  `cf_clearance` 到底在不在；不在时还会多打一行提示。

## 还是被 CF 403 时：对齐三项（cf_clearance / UA / 指纹）

2026-12-04 用户 Mac 实测：`--from-browser ego` 读 cookie 成功，但请求仍被
Cloudflare 403 挑战。脚本客户端要复用浏览器登录态，需要三项与签发环境一致：

1. **cf_clearance 在不在**：先看 stderr 的发送名单。`cf_clearance` 是浏览器过
   Cloudflare 挑战后才签发的；名单里没有它，多半是这个 profile 还没在该浏览器
   里过过挑战——先在该浏览器打开 linux.do、过一次验证（能正常看到页面）再重试。
2. **UA 一致**：`cf_clearance` 与签发它的 **User-Agent 绑定**，CLI 默认 UA 是
   Chrome 131/Linux，和你 Mac 上浏览器的真实 UA 对不上时照样被拦。用
   `--user-agent "<真实 UA>"` 覆盖。查真实 UA 的方法：在那个浏览器里打开任意
   页面，按 F12 打开开发者工具，在 Console 里输入 `navigator.userAgent` 回车，
   把输出的整串字符串复制下来填进去。
3. **TLS 指纹一致（可选）**：纯标准库请求的 TLS 指纹和浏览器不同，CF 可能仅凭
   这一点就发挑战。装了可选依赖 curl_cffi 后可加 `--impersonate`，请求改走
   curl_cffi 模拟 Chrome 的 TLS 指纹，让本机脚本客户端的指纹与浏览器一致、
   复用你自己的登录态：

   ```bash
   python3 -m pip install curl_cffi        # 一次性，可选依赖
   python3 ldo.py --from-browser ego --impersonate whoami
   ```

   `--impersonate` 默认不启用，不加时仍走标准库 urllib、保持零依赖；没装
   curl_cffi 时会明确报错并给出上面的安装命令，**不会静默降级**。注意
   `--impersonate` 且未指定 `--user-agent` 时，CLI 不发自己的 UA 头，用
   curl_cffi 指纹自带的 UA；若 cf_clearance 是在你浏览器里签发的，建议同时用
   `--user-agent` 填那个浏览器的真实 UA，两边对齐。

## 实测记录（2026-12-04，本机 Muse VM）

- 匿名请求真实站 `https://linux.do/latest.json`、`/t/-/3272121.json`、`/search.json`、`/site.json`：
  **全部被 Cloudflare 托管挑战拦截**，HTTP 403，响应头 `Cf-Mitigated: challenge`、`Server: cloudflare`，
  CLI 正确识别并以退出码 3 报错。这与 fluxdo 源码注释一致：纯 HTTP 客户端没有浏览器 TLS 指纹，
  连 /session/csrf 都会被 CF 判 bot。**未做任何绕过或对抗检测的尝试。**
- 解析与输出逻辑用本地假 Discourse 服务器（罐头 JSON）全量验证通过：
  latest/topic/search/categories/whoami 的 JSON 与 --human 输出、--raw 透传、
  Netscape 格式 cookie 文件解析（正确组装出 Cookie 头）均无问题。
- 带有效 cookie 的真实站实测**尚未做**（手头没有可用的 linux.do 登录 cookie，也不向用户索要密码）。
  等用户提供从自己浏览器导出的 cookie 文件后，先跑 `whoami` 验证，再跑其余命令补测。
- `--from-browser` 已在 Linux 上离线全量测试（2026-12-04）：假 Discourse 服务器 +
  假 Firefox profile（无 `_t` 的 profile 被跳过、多 `_t` 时 whoami 探测选对、
  `--save-cookie` 落盘 600 且之后可脱离浏览器复用）、假 Chromium/Ego profile
  （profile 扫描与选择）、Chromium v10 解密与造密文做往返（含新版 Chrome 的
  32 字节域名哈希前缀处理）全部通过。
- **用户 Mac 真实环境实测（2026-12-04）**：`python3 ldo.py --from-browser ego whoami`
  **cookie 读取成功**——Ego Lite / Default，含 `_t`，钥匙串解密通过，Mac 钥匙串
  环节就此验证完毕；但请求**仍被 Cloudflare 403 挑战拦截**。当时版本不打印发送
  的 cookie 名单，无从判断 `cf_clearance` 是否在内。本轮针对性改进（已在 Linux
  上用假服务器 + 假 profile 回归测试）：stderr 打印实际发送的 cookie 名字列表
  （含 cf_clearance 缺失提示）、新增 `--user-agent`、新增可选 `--impersonate`
  （未装 curl_cffi 时退出码 2 明确报错且不发请求）。**待 cf_clearance / UA /
  指纹三项对齐后，在用户 Mac 上复测。**

## 与既有工作的关系

LINUX DO 羊毛盯梢目标（~/workspace/goals/linux-do/）目前走 RSS 摘要 + seen_ids 去重。
本 CLI 提供结构化 JSON API 读取（分类、标签、计数、楼层原文），可在 cookie 可用后
作为盯梢的数据源升级选项，但不要未经实测就替换现有的 cron 数据路径。
