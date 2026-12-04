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
- 全局开关 `--base`、`--cookie-file`、`--timeout` 放在子命令前；`--human`/`--raw` 前后均可。
- 退出码：0 成功；3 被 Cloudflare 挑战；4 限流；5 需要登录/cookie 失效；1 其他错误。

## 鉴权（可选）

匿名只能读公开内容，且容易被 Cloudflare 拦（见下）。读登录可见内容时带 cookie：

- `--cookie-file <路径>`，或环境变量 `LINUXDO_COOKIE_FILE`（文件路径）、`LINUXDO_COOKIE`（整段 Cookie 头）。
- 默认自动尝试 `~/.config/linux-do/cookie.txt`。
- 文件格式三种均可：整段 Cookie 头字符串、逐行 `key=value`、浏览器导出的 Netscape cookies.txt。
- 文件权限设 600。凭据不写进代码、不出现在输出里。
- cookie 需要的关键项：`_t`（登录令牌）、`_forum_session`、`cf_clearance`。
  注意 `cf_clearance` 与出口 IP 和 UA 绑定，从本地浏览器导出后拿到另一台服务器上可能直接失效。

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

## 与既有工作的关系

LINUX DO 羊毛盯梢目标（~/workspace/goals/linux-do/）目前走 RSS 摘要 + seen_ids 去重。
本 CLI 提供结构化 JSON API 读取（分类、标签、计数、楼层原文），可在 cookie 可用后
作为盯梢的数据源升级选项，但不要未经实测就替换现有的 cron 数据路径。
