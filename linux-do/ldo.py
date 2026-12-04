#!/usr/bin/env python3
"""ldo — linux.do 只读命令行工具（Discourse JSON API）。

设计依据见 research/fluxdo-notes.md：端点与请求头对齐第三方客户端
fluxdo 的实现，全是 Discourse 标准只读 GET 端点。不做登录、不做写操作。

鉴权（可选，读登录可见内容时才需要）：
  --cookie-file PATH        cookie 文件（600 权限），三种格式均可：
                            整段 Cookie 头字符串 / key=value 逐行 / Netscape cookies.txt
  环境变量 LINUXDO_COOKIE_FILE   同上，文件路径
  环境变量 LINUXDO_COOKIE        整段 Cookie 头字符串
  默认自动尝试 ~/.config/linux-do/cookie.txt（存在才用）
凭据只从外部读，绝不写进本文件或任何输出。

输出：默认 JSON（便于脚本消费）；--human 人类可读；--raw 原样输出 API JSON。
退出码：0 成功；1 一般错误；2 参数错误；3 被 Cloudflare 挑战；4 限流 429；5 需要登录（401/403 且非 CF）。
"""

import argparse
import gzip
import html
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE_DEFAULT = "https://linux.do"
# 与 fluxdo 默认降级 UA 对齐（Chrome 131, Linux 桌面）。带 cookie 时 UA 要与
# 导出 cookie 的浏览器尽量一致，否则 cf_clearance 可能失效。
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
DEFAULT_COOKIE_FILE = os.path.expanduser("~/.config/linux-do/cookie.txt")


# ---------- cookie 读取 ----------

def parse_cookie_text(text):
    """把 cookie 文件内容解析成 Cookie 头字符串。支持三种格式。"""
    text = text.strip()
    if not text:
        return ""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    # Netscape cookies.txt：制表符分隔 7 列，域名开头
    if lines and all("\t" in ln for ln in lines if not ln.startswith("#")):
        pairs = []
        for ln in lines:
            if ln.startswith("#") or "\t" not in ln:
                continue
            parts = ln.split("\t")
            if len(parts) >= 7:
                pairs.append(f"{parts[5]}={parts[6]}")
        return "; ".join(pairs)
    # 整段就是 Cookie 头（含 "; "）
    if "; " in text or ("=" in text and "\n" not in text):
        return text.replace("\n", " ")
    # 逐行 key=value
    pairs = []
    for ln in lines:
        if ln.startswith("#"):
            continue
        if "=" in ln:
            pairs.append(ln.strip())
    return "; ".join(pairs)


def load_cookie(args):
    path = args.cookie_file or os.environ.get("LINUXDO_COOKIE_FILE")
    if path:
        with open(path, "r", encoding="utf-8") as f:
            return parse_cookie_text(f.read()), f"file:{path}"
    env_cookie = os.environ.get("LINUXDO_COOKIE")
    if env_cookie:
        return parse_cookie_text(env_cookie), "env:LINUXDO_COOKIE"
    if os.path.exists(DEFAULT_COOKIE_FILE):
        with open(DEFAULT_COOKIE_FILE, "r", encoding="utf-8") as f:
            return parse_cookie_text(f.read()), f"file:{DEFAULT_COOKIE_FILE}"
    return "", "none"


# ---------- HTTP ----------

class LdoError(Exception):
    def __init__(self, message, code=1):
        super().__init__(message)
        self.code = code


def looks_like_cf_challenge(status, headers, body_text):
    if status not in (403, 503):
        return False
    # 最可靠的信号：CF 在响应头里明示这是挑战页
    mitigated = (headers.get("Cf-Mitigated") or "").lower() if headers else ""
    if "challenge" in mitigated:
        return True
    low = body_text[:4000].lower()
    markers = ("just a moment", "challenge-platform", "cf-chl", "cloudflare",
               "attention required", "checking your browser")
    return any(m in low for m in markers)


def read_error_body(e):
    """尽力读 HTTPError 的响应体；连接被截断时用已读到的部分，不抛异常。"""
    import http.client
    try:
        raw = e.read()
    except http.client.IncompleteRead as ir:
        raw = ir.partial or b""
    except Exception:
        raw = b""
    try:
        if e.headers and e.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
    except Exception:
        pass
    return raw.decode("utf-8", errors="replace")


def fetch_json(base, path, cookie, timeout=30, extra_params=None):
    url = base.rstrip("/") + path
    if extra_params:
        url += "?" + urllib.parse.urlencode(extra_params)
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "X-Requested-With": "XMLHttpRequest",
        "Referer": base.rstrip("/") + "/",
        "Accept-Encoding": "gzip",
    }
    if cookie:
        headers["Cookie"] = cookie
        headers["Discourse-Present"] = "true"
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            if resp.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = read_error_body(e)
        if looks_like_cf_challenge(e.code, e.headers, body):
            raise LdoError(
                "被 Cloudflare 挑战拦截（HTTP %d）。纯脚本客户端没有浏览器 TLS 指纹，"
                "需要带浏览器导出的 cookie（含 cf_clearance，且 UA/出口 IP 要与导出时一致），"
                "或改用浏览器访问。见 research/fluxdo-notes.md。" % e.code, code=3)
        if e.code == 429:
            ra = e.headers.get("Retry-After", "未知")
            raise LdoError(f"被限流（HTTP 429），Retry-After: {ra}。降低频率后再试。", code=4)
        if e.code in (401, 403):
            raise LdoError(
                f"HTTP {e.code}：内容需要登录或无权访问。带上有效 cookie 再试"
                "（--cookie-file 或 LINUXDO_COOKIE）。", code=5)
        raise LdoError(f"HTTP {e.code}: {body[:300]}")
    except urllib.error.URLError as e:
        raise LdoError(f"网络错误：{e.reason}")


# ---------- 数据裁剪 ----------

def topic_url(base, topic_id):
    return f"{base.rstrip('/')}/t/topic/{topic_id}"


def trim_topic(base, t):
    return {
        "id": t.get("id"),
        "title": t.get("title"),
        "url": topic_url(base, t.get("id")),
        "category_id": t.get("category_id"),
        "tags": t.get("tags", []),
        "posts_count": t.get("posts_count"),
        "reply_count": t.get("reply_count"),
        "views": t.get("views"),
        "like_count": t.get("like_count"),
        "created_at": t.get("created_at"),
        "last_posted_at": t.get("last_posted_at"),
        "last_poster_username": t.get("last_poster_username"),
        "pinned": t.get("pinned", False),
        "visible": t.get("visible", True),
    }


_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def cooked_to_text(cooked):
    if not cooked:
        return ""
    text = re.sub(r"<br\s*/?>", "\n", cooked)
    text = re.sub(r"</p>\s*<p>", "\n\n", text)
    text = _TAG_RE.sub("", text)
    text = html.unescape(text)
    return _WS_RE.sub(" ", text).strip()


def trim_post(p):
    like_count = None
    for a in p.get("actions_summary") or []:
        if a.get("id") == 2:
            like_count = a.get("count")
    return {
        "id": p.get("id"),
        "post_number": p.get("post_number"),
        "username": p.get("username"),
        "created_at": p.get("created_at"),
        "reply_to_post_number": p.get("reply_to_post_number"),
        "like_count": like_count,
        "text": cooked_to_text(p.get("cooked", "")),
    }


# ---------- 命令 ----------

def cmd_latest(args, cookie):
    data = fetch_json(args.base, "/latest.json", cookie, args.timeout,
                      {"page": args.page} if args.page else None)
    topics = [trim_topic(args.base, t)
              for t in data.get("topic_list", {}).get("topics", [])]
    return {"kind": "latest", "page": args.page,
            "count": len(topics[:args.limit]),
            "topics": topics[:args.limit]}


def cmd_topic(args, cookie):
    data = fetch_json(args.base, f"/t/-/{args.id}.json", cookie, args.timeout)
    posts = [trim_post(p) for p in
             data.get("post_stream", {}).get("posts", [])][:args.posts]
    stream = data.get("post_stream", {}).get("stream", [])
    return {
        "kind": "topic",
        "id": data.get("id"),
        "title": data.get("title"),
        "url": topic_url(args.base, data.get("id")),
        "category_id": data.get("category_id"),
        "tags": data.get("tags", []),
        "posts_count": data.get("posts_count"),
        "views": data.get("views"),
        "created_at": data.get("created_at"),
        "posts_returned": len(posts),
        "posts_total_in_stream": len(stream),
        "posts": posts,
    }


def cmd_search(args, cookie):
    data = fetch_json(args.base, "/search.json", cookie, args.timeout,
                      {"q": args.query})
    topics_by_id = {t["id"]: t for t in data.get("topics", [])}
    results = []
    for p in data.get("posts", [])[:args.limit]:
        t = topics_by_id.get(p.get("topic_id"), {})
        results.append({
            "topic_id": p.get("topic_id"),
            "title": t.get("title"),
            "url": topic_url(args.base, p.get("topic_id")),
            "post_number": p.get("post_number"),
            "username": p.get("username"),
            "created_at": p.get("created_at"),
            "blurb": p.get("blurb", ""),
        })
    return {"kind": "search", "query": args.query,
            "count": len(results), "results": results}


def cmd_categories(args, cookie):
    data = fetch_json(args.base, "/site.json", cookie, args.timeout)
    cats = []
    for c in data.get("categories", []):
        cats.append({
            "id": c.get("id"),
            "name": c.get("name"),
            "slug": c.get("slug"),
            "parent_category_id": c.get("parent_category_id"),
            "topic_count": c.get("topic_count"),
            "post_count": c.get("post_count"),
            "description": c.get("description_text") or "",
            "read_restricted": c.get("read_restricted", False),
        })
    return {"kind": "categories", "count": len(cats), "categories": cats}


def cmd_whoami(args, cookie):
    if not cookie:
        raise LdoError("未提供 cookie，当前是匿名状态。", code=5)
    data = fetch_json(args.base, "/session/current.json", cookie, args.timeout)
    u = data.get("current_user")
    if not u:
        raise LdoError("cookie 已失效：服务端没有返回 current_user。", code=5)
    return {"kind": "whoami", "user": {
        "id": u.get("id"), "username": u.get("username"),
        "name": u.get("name"), "trust_level": u.get("trust_level"),
        "admin": u.get("admin", False), "moderator": u.get("moderator", False),
    }}


# ---------- 人类可读输出 ----------

def print_human(result):
    kind = result["kind"]
    if kind == "latest":
        for t in result["topics"]:
            print(f"[{t['id']}] {t['title']}")
            print(f"    {t['url']}  回复 {t['reply_count']} 浏览 {t['views']} "
                  f"最后回复 {t['last_posted_at']} by {t['last_poster_username']}")
    elif kind == "topic":
        print(f"{result['title']}")
        print(f"{result['url']}  共 {result['posts_count']} 楼，"
              f"本次返回 {result['posts_returned']}/{result['posts_total_in_stream']}")
        for p in result["posts"]:
            print(f"\n#{p['post_number']} {p['username']} {p['created_at']}")
            print(p["text"][:500])
    elif kind == "search":
        for r in result["results"]:
            print(f"[{r['topic_id']}] {r['title']}")
            print(f"    {r['url']}  #{r['post_number']} {r['username']}: {r['blurb'][:120]}")
    elif kind == "categories":
        for c in result["categories"]:
            lock = "（需登录）" if c["read_restricted"] else ""
            print(f"[{c['id']}] {c['name']} ({c['slug']}){lock}  "
                  f"话题 {c['topic_count']} 帖子 {c['post_count']}")
    elif kind == "whoami":
        u = result["user"]
        print(f"{u['username']} (id {u['id']}) 信任等级 {u['trust_level']}")


# ---------- 入口 ----------

def build_parser():
    p = argparse.ArgumentParser(prog="ldo", description="linux.do 只读 CLI（Discourse JSON API）")
    p.add_argument("--base", default=BASE_DEFAULT, help="站点基地址，默认 https://linux.do")
    p.add_argument("--cookie-file", default=None, help="cookie 文件路径（600 权限）")
    p.add_argument("--timeout", type=int, default=30, help="请求超时秒数，默认 30")
    p.add_argument("--human", action="store_true", help="人类可读输出（默认 JSON）")
    p.add_argument("--raw", action="store_true", help="原样输出 API 返回的 JSON")
    # 子命令后面也要能跟 --human/--raw，所以再挂一份到每个子命令
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--human", action="store_true",
                        help="人类可读输出（默认 JSON）")
    common.add_argument("--raw", action="store_true",
                        help="原样输出 API 返回的 JSON")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("latest", parents=[common], help="最新话题列表")
    s.add_argument("--page", type=int, default=0, help="页码，默认 0")
    s.add_argument("--limit", type=int, default=30, help="最多返回条数，默认 30")
    s.set_defaults(func=cmd_latest)

    s = sub.add_parser("topic", parents=[common], help="话题详情与楼层")
    s.add_argument("id", type=int, help="话题 ID")
    s.add_argument("--posts", type=int, default=20, help="返回楼层数，默认 20")
    s.set_defaults(func=cmd_topic)

    s = sub.add_parser("search", parents=[common], help="搜索帖子")
    s.add_argument("query", help="关键词（支持 Discourse 搜索语法）")
    s.add_argument("--limit", type=int, default=20, help="最多返回条数，默认 20")
    s.set_defaults(func=cmd_search)

    s = sub.add_parser("categories", parents=[common], help="分类列表")
    s.set_defaults(func=cmd_categories)

    s = sub.add_parser("whoami", parents=[common], help="用 cookie 验证当前登录用户")
    s.set_defaults(func=cmd_whoami)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        cookie, source = load_cookie(args)
    except OSError as e:
        print(f"读取 cookie 文件失败：{e}", file=sys.stderr)
        return 1
    if args.raw:
        # --raw 需要回到各端点原始响应，这里按命令重取原始 JSON
        if args.command == "latest":
            path, params = "/latest.json", ({"page": args.page} if args.page else None)
        elif args.command == "topic":
            path, params = f"/t/-/{args.id}.json", None
        elif args.command == "search":
            path, params = "/search.json", {"q": args.query}
        elif args.command == "categories":
            path, params = "/site.json", None
        else:  # whoami
            path, params = "/session/current.json", None
        try:
            data = fetch_json(args.base, path, cookie, args.timeout, params)
        except LdoError as e:
            print(f"错误：{e}", file=sys.stderr)
            return e.code
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    try:
        result = args.func(args, cookie)
    except LdoError as e:
        print(f"错误：{e}", file=sys.stderr)
        return e.code
    result["auth"] = "cookie" if cookie else "anonymous"
    if args.human:
        print_human(result)
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
