# fluxdo 如何与 linux.do 通信（研读笔记）

来源仓库：https://github.com/Lingyan000/fluxdo （Flutter 第三方客户端，本笔记基于 master 分支源码研读，关键文件已存放在本目录 src/ 下）

## 结论先行

- fluxdo 用的是 **Discourse 官方 JSON API**，没有自有后端。基地址 `https://linux.do`（lib/constants.dart 中 `AppConstants.baseUrl`）。
- 网络层是 Dio（lib/services/network/discourse_dio.dart），服务层按资源拆分在 lib/services/discourse/ 下（_topics.dart、_search.dart、_categories.dart、_notifications.dart 等），一个端点一个方法。
- 鉴权靠浏览器会话 cookie，不用 Discourse 管理员 API Key。

## 请求头（对齐网页端，见 discourse_service.dart 与 request_header_interceptor.dart）

- `User-Agent`：真实 WebView/浏览器 UA。默认降级 UA 对齐 Chrome 131，注释明确写了版本太旧会被 Cloudflare 拦。App 实际用的是设备 WebView 的真实 UA。
- `Accept: application/json, text/javascript, */*; q=0.01`
- `Accept-Language: zh-CN,zh;q=0.9,en;q=0.8`
- `X-Requested-With: XMLHttpRequest`
- `Origin: https://linux.do`、`Referer: https://linux.do/`
- `Sec-Fetch-Dest: empty`、`Sec-Fetch-Mode: cors`、`Sec-Fetch-Site: same-origin`
- 登录态时带 `Discourse-Present: true`
- 写操作另带 `X-CSRF-Token`（见下）。

## 登录与鉴权

- 现在的登录方式是 **WebView 登录页**：用户在内置 WebView 里完成网页登录（含 hCaptcha 人机验证），App 再从 WebView 的 cookie jar 里收割会话 cookie（lib/services/discourse/_login.dart、_auth.dart）。
- 关键 cookie：
  - `_t`：Discourse 的登录令牌，是主鉴权凭据。`isAuthenticated` 的判断就是本地有没有 `_t`。服务端凭 `_t` 认人，只读请求带上它就能读登录可见内容。
  - `_forum_session`：会话 cookie，与 CSRF token 绑定，登录后会轮换。
  - `cf_clearance`：Cloudflare 放行 cookie，登出时也会保留不清掉。
  - 另有 `_rt`（remember token）等次要 cookie。
- 原生账号密码登录（POST /session.json）已弃用，原因有二：一是登录前要过 hCaptcha（先 POST /hcaptcha/create.json 换一个 2 分钟有效的 `h_captcha_temp_id` cookie）；二是纯 HTTP 客户端连 GET /session/csrf 都会被 Cloudflare 按 **TLS 指纹** 判 bot 返回 403（源码注释为实测结论）。
- 会话有效性验证：GET /session/current.json。
- 兜底自愈：fluxdo 还支持 Discourse 的 **User API Key**（用户授权生成，请求头 `Discourse-User-Api-Key` + `Discourse-User-Api-Client-Id`），在 cookie 会话失效时用它静默换发新的 `_t`。这是官方机制，日后若要给服务器 CLI 做长期鉴权，这是比存 cookie 更正的路，但生成时需要用户在网页端授权一次。

## CSRF

- 写操作（POST/PUT/DELETE）前先 GET /session/csrf 拿 token，放在 `X-CSRF-Token` 请求头里；服务端返回 BAD CSRF 时清掉本地缓存重新取。
- 只读 GET 不需要 CSRF。这是本 CLI 只做只读的另一个理由：避开 CSRF 与 /session/csrf 被 CF 拦的问题。

## Cloudflare 的处理方式

- fluxdo 不做协议层绕过：靠 WebView（真实浏览器内核与 TLS 指纹）弹出挑战页让用户过验证，拿到 `cf_clearance` 后连同 UA 一起复用；拦截器识别挑战响应（CfChallengeService.isCfChallengeResponse）后触发重新验证，429 要区分是挑战型还是真限流并尊重 Retry-After。
- 推论：服务器上的纯脚本客户端（curl、Python urllib/requests）没有浏览器 TLS 指纹，**未登录的公开读取也可能被 CF 挑战**，实测结果见 CLI 的 README 与 skill。带上浏览器里导出的 cookie（含 cf_clearance，且 UA 要与导出时一致）是 fluxdo 思路在脚本侧的对应做法。cf_clearance 与出口 IP 绑定，换服务器要重新导出。

## 关键端点（均为 Discourse 标准端点）

- 最新话题：GET /latest.json（可带 page 参数翻页）
- 分类话题：GET /c/{slug}/{id}/l/latest.json，过滤器还有 new/unread/top/hot：GET /new.json、/unread.json、/top.json、/hot.json
- 话题详情：GET /t/{id}.json（或 /t/-/{id}.json），楼层分页 GET /t/{id}/posts.json?post_ids[]=…
- 搜索：GET /search.json?q=关键词
- 分类列表：GET /site.json（categories 在其中），单个分类 GET /c/{id}/show.json，标签 GET /tags.json
- 通知：GET /notifications（需登录），已读标记 PUT /notifications/mark-read（写操作，本 CLI 不做）
- 当前会话：GET /session/current.json

## 对本 CLI 的设计影响

- 只读 GET + 标准端点即可覆盖 latest/topic/search/categories，不碰登录与写操作。
- 请求头尽量对齐 fluxdo（浏览器 UA、X-Requested-With、Referer 等），降低被 CF 误伤的概率，但不承诺能过 CF，实测为准。
- 鉴权预留：从环境变量或 600 权限文件读 cookie（`_t`、`_forum_session`、`cf_clearance` 等整段 Cookie 头），代码与仓库里不落任何凭据。
